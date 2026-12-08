"""Extract text from PDF bytes in a worker process, within time, size and memory limits.

A PDF is untrusted input: a malformed or hostile file can make a parser loop forever, use a lot
of memory or crash. So FileDora parses PDFs in a separate worker process
(:mod:`filedora.documents.worker`) and gives it only the file's bytes, which the file policy has
already read. The worker never sees a path.

One extractor serves one run (one question). It starts the worker on first use and reuses it
for every PDF. A PDF that takes longer than its time limit, or a worker that crashes or sends a
malformed reply, ends in a skipped file, and a new worker starts for the next PDF. Once the
run's PDF time budget is spent, every further PDF is skipped without being sent.
"""

import contextlib
import queue
import subprocess
import sys
import threading
import time
import weakref
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import IO

from filedora.documents.worker import decode_reply, read_message, write_message
from filedora.policy.access import FileSkipped, SkipReason

_SKIP_FOR_STATUS = {
    "encrypted": SkipReason.ENCRYPTED,
    "no_text": SkipReason.NO_TEXT,
    "too_large": SkipReason.TOO_LARGE,
    "parse_failed": SkipReason.PARSE_FAILED,
}
_REPLY_OVERHEAD = 64
"""Room for the status line on top of the text limit."""


@dataclass(frozen=True)
class PdfLimits:
    max_pdf_bytes: int
    """Largest PDF file sent to the worker."""
    seconds_per_file: float
    """Time for one PDF; past it the worker is stopped and the PDF skipped."""
    seconds_per_run: float
    """Time for all PDFs in one run; past it further PDFs are skipped without being sent."""
    max_text_bytes: int
    """Most text (UTF-8) taken from one PDF; past it the PDF is skipped as too large."""
    worker_memory_bytes: int
    """Memory limit of the worker process (Linux only)."""
    seconds_to_start: float
    """Time for a new worker to start and load the PDF library. Not part of the budgets."""


def worker_command(limits: PdfLimits) -> list[str]:
    """The command that starts the real worker. It names no file."""
    return [
        sys.executable,
        "-I",
        "-m",
        "filedora.documents.worker",
        str(limits.max_pdf_bytes),
        str(limits.max_text_bytes),
        str(limits.worker_memory_bytes),
    ]


class _Worker:
    """One running worker process, with a thread that collects its replies."""

    def __init__(self, command: Sequence[str], max_reply_bytes: int) -> None:
        self.process = subprocess.Popen(  # noqa: S603 - fixed command, no shell, no user input
            list(command),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        # Safety net: kill the process if this object is dropped without stop().
        weakref.finalize(self, _kill, self.process)
        self.replies: queue.Queue[bytes | None] = queue.Queue()
        stdout = self.process.stdout
        assert stdout is not None  # noqa: S101 - set by stdout=PIPE
        threading.Thread(target=self._collect, args=(stdout, max_reply_bytes), daemon=True).start()

    def _collect(self, stdout: IO[bytes], max_reply_bytes: int) -> None:
        # None means the worker ended, crashed or sent something malformed.
        try:
            while True:
                message = read_message(stdout, max_bytes=max_reply_bytes)
                self.replies.put(message)
                if message is None:
                    return
        except (OSError, ValueError):
            self.replies.put(None)

    def send(self, data: bytes) -> None:
        """Send ``data`` from another thread, so a worker that never reads cannot block us."""
        stdin = self.process.stdin
        assert stdin is not None  # noqa: S101 - set by stdin=PIPE

        def write() -> None:
            # If the worker ended, its missing reply reports the failure.
            with contextlib.suppress(OSError, ValueError):
                write_message(stdin, data)

        threading.Thread(target=write, daemon=True).start()

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        for stream in (self.process.stdin, self.process.stdout):
            if stream is not None:
                with contextlib.suppress(OSError):
                    stream.close()


def _kill(process: "subprocess.Popen[bytes]") -> None:
    if process.poll() is None:
        process.kill()
        process.wait()


class PdfExtractor:
    """PDF text for one run. Use it as a context manager, or call :meth:`close`."""

    def __init__(
        self,
        limits: PdfLimits,
        *,
        command: Sequence[str] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limits = limits
        self._command = list(command) if command is not None else worker_command(limits)
        self._monotonic = monotonic
        self._worker: _Worker | None = None
        self._seconds_spent = 0.0
        self._closed = False
        self.workers_started = 0

    @property
    def process(self) -> "subprocess.Popen[bytes] | None":
        """The running worker process, if any (for tests and diagnostics)."""
        return self._worker.process if self._worker is not None else None

    def extract(self, data: bytes) -> str:
        """The text of the PDF in ``data``, or :class:`FileSkipped` with the reason."""
        if self._closed:
            raise RuntimeError("the PDF extractor is closed")
        if len(data) > self._limits.max_pdf_bytes:
            raise FileSkipped(SkipReason.TOO_LARGE)
        time_left = self._limits.seconds_per_run - self._seconds_spent
        if time_left <= 0:
            raise FileSkipped(SkipReason.TIME_LIMIT)
        worker = self._ready_worker()
        timeout = min(self._limits.seconds_per_file, time_left)
        started = self._monotonic()
        worker.send(data)
        try:
            reply = worker.replies.get(timeout=timeout)
        except queue.Empty:
            self._discard_worker()
            raise FileSkipped(SkipReason.TIME_LIMIT) from None
        finally:
            self._seconds_spent += self._monotonic() - started
        if reply is None:
            self._discard_worker()
            raise FileSkipped(SkipReason.PARSE_FAILED)
        try:
            status, text = decode_reply(reply)
        except ValueError:
            self._discard_worker()
            raise FileSkipped(SkipReason.PARSE_FAILED) from None
        if status != "ok":
            raise FileSkipped(_SKIP_FOR_STATUS[status])
        return text

    def close(self) -> None:
        """Stop the worker. The extractor cannot be used afterwards."""
        self._closed = True
        self._discard_worker()

    def __enter__(self) -> "PdfExtractor":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def _ready_worker(self) -> _Worker:
        if self._worker is not None:
            return self._worker
        max_reply = self._limits.max_text_bytes + _REPLY_OVERHEAD
        worker = _Worker(self._command, max_reply)
        self.workers_started += 1
        self._worker = worker
        try:
            ready = worker.replies.get(timeout=self._limits.seconds_to_start)
        except queue.Empty:
            ready = None
        if ready != b"ready":
            self._discard_worker()
            raise FileSkipped(SkipReason.PARSE_FAILED)
        return worker

    def _discard_worker(self) -> None:
        if self._worker is not None:
            self._worker.stop()
            self._worker = None
