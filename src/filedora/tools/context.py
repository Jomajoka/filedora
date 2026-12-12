"""What a tool call needs: the file policy, a clock, limits and this run's file IDs.

The engine builds one context per run (one question, or one ``filedora search``). Tools receive
their limits here instead of importing them, so ``tools/`` never depends on ``engine/``.

The context also keeps what the run has seen: the first scan of the approved folders, and the
text of each file read through the policy (or why it was skipped). Later searches in the same
run reuse them instead of walking the folders and reading the files again, and so do the words
each text is split into for matching. The text and words stay in memory only, up to
``ToolLimits.max_cached_text_bytes``, and goes when the run ends. Files added during a run are
seen by the next run.

PDF text comes from a PDF worker process (:mod:`filedora.documents.pdf`), started on the first
PDF of the run. Whoever creates the context must close it, which stops the worker: use it as a
context manager.
"""

import os
import sys
import time
from collections.abc import Callable, Generator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType

from filedora.clock import Clock
from filedora.documents.pdf import PdfExtractor, PdfLimits
from filedora.policy.access import FileEntry, FilePolicy, FileSkipped, ScanResult, SkipReason
from filedora.tools.words import WordStats, word_stats
from filedora.types import FileRecord


@dataclass(frozen=True)
class ToolLimits:
    max_results: int
    """Hits returned per search."""
    max_entries: int
    """Files and folders examined per search."""
    max_file_bytes: int
    """Largest file searched or read."""
    max_read_lines: int
    max_read_chars: int
    max_snippets: int
    max_snippet_chars: int
    max_cached_text_bytes: int
    """Memory for the text kept per run; files past it are read again when needed."""
    pdf: PdfLimits
    """Limits for PDF files and the PDF worker (``max_file_bytes`` does not apply to PDFs)."""
    read_threads: int = 1
    """Threads reading text files ahead of a search (:meth:`ToolContext.read_texts`). Kept low
    so a search does not load the computer's disk; 1 reads one file at a time."""


class FileRegistry:
    """Short IDs (``f1``, ``f2``, ...) for the files found during one run.

    The model only ever sees IDs and reads files by ID, so it never supplies a path. The same
    path always gets the same ID within a run.
    """

    def __init__(self) -> None:
        self._by_id: dict[str, FileEntry] = {}
        self._ids: dict[str, str] = {}

    def register(self, entry: FileEntry) -> str:
        key = os.path.normcase(str(entry.path))
        file_id = self._ids.get(key)
        if file_id is None:
            file_id = f"f{len(self._ids) + 1}"
            self._ids[key] = file_id
        # Keep the newest identity, so a later read checks against the latest scan.
        self._by_id[file_id] = entry
        return file_id

    def get(self, file_id: str) -> FileEntry | None:
        return self._by_id.get(file_id)


@dataclass
class ToolContext:
    policy: FilePolicy
    clock: Clock
    limits: ToolLimits
    files: FileRegistry = field(default_factory=FileRegistry)
    deadline: float | None = None
    """A value of ``monotonic`` after which searches stop. Give the policy the same clock."""
    monotonic: Callable[[], float] = time.monotonic
    _scan: ScanResult | None = field(default=None, init=False, repr=False)
    _texts: dict[FileEntry, str | SkipReason] = field(default_factory=dict, init=False, repr=False)
    _words: dict[FileEntry, WordStats] = field(default_factory=dict, init=False, repr=False)
    _cached_text_bytes: int = field(default=0, init=False, repr=False)
    _pdf: PdfExtractor | None = field(default=None, init=False, repr=False)

    def scan(self) -> ScanResult:
        """The files in the approved folders. The first call scans; later calls reuse it.

        Callers must not change the result: copy ``skipped`` before counting into it.
        """
        if self._scan is None:
            self._scan = self.policy.scan(
                max_entries=self.limits.max_entries, deadline=self.deadline
            )
        return self._scan

    def read_text(self, entry: FileEntry, read: Callable[[], str] | None = None) -> str:
        """The file's text, read through the policy at most once per run while it fits the cap.

        Raises :class:`FileSkipped` for files over the size limit and for files the policy
        refuses. A refusal is kept, so the file is not tried again in this run. PDF text comes
        from the PDF worker, which receives only the bytes the policy read. ``read`` (from
        :meth:`read_texts`) gives the result of a policy read already started for a text file.
        """
        is_pdf = extension_of(entry.path) == "pdf"
        max_bytes = self.limits.pdf.max_pdf_bytes if is_pdf else self.limits.max_file_bytes
        if entry.size_bytes > max_bytes:
            raise FileSkipped(SkipReason.TOO_LARGE)
        kept = self._texts.get(entry)
        if isinstance(kept, SkipReason):
            raise FileSkipped(kept)
        if kept is not None:
            return kept
        try:
            if is_pdf:
                text = self._pdf_text(entry)
            elif read is not None:
                text = read()
            else:
                text = self.policy.read_text(entry, max_bytes=max_bytes)
        except FileSkipped as e:
            self._texts[entry] = e.reason
            raise
        size = sys.getsizeof(text)
        if self._cached_text_bytes + size <= self.limits.max_cached_text_bytes:
            self._texts[entry] = text
            self._cached_text_bytes += size
        return text

    def read_texts(
        self, entries: Sequence[FileEntry], extensions: frozenset[str]
    ) -> Generator[tuple[FileEntry, str | FileSkipped | None]]:
        """Each of ``entries`` in order, with its text, why it was skipped, or ``None`` when its
        extension is not in ``extensions`` (so it has no text to search).

        Text files not yet kept are read through the policy on ``limits.read_threads`` threads,
        a few files ahead of the caller; everything else (the cache, skip reasons, PDFs) happens
        on the caller's thread, in order, exactly as :meth:`read_text`. When the caller stops
        early, reads not yet started are cancelled and those running finish before this returns,
        so no file is read after the caller is done. Close the iterator to stop early. Stops
        before reading anything more once the run's deadline has passed.
        """
        threads = self.limits.read_threads
        pool = (
            ThreadPoolExecutor(threads, thread_name_prefix="filedora-read") if threads > 1 else None
        )
        pending: dict[int, Future[str]] = {}
        ahead = 0

        def worth_reading(entry: FileEntry) -> bool:
            extension = extension_of(entry.path)
            return (
                extension in extensions
                and extension != "pdf"
                and entry not in self._texts
                and entry.size_bytes <= self.limits.max_file_bytes
            )

        try:
            for i, entry in enumerate(entries):
                if self.deadline is not None and self.monotonic() >= self.deadline:
                    return
                while pool is not None and ahead < min(len(entries), i + threads * 8):
                    if worth_reading(entries[ahead]):
                        pending[ahead] = pool.submit(
                            self.policy.read_text,
                            entries[ahead],
                            max_bytes=self.limits.max_file_bytes,
                        )
                    ahead += 1
                if extension_of(entry.path) not in extensions:
                    yield entry, None
                    continue
                future = pending.pop(i, None)
                try:
                    text = self.read_text(entry, future.result if future is not None else None)
                except FileSkipped as e:
                    yield entry, e
                else:
                    yield entry, text
        finally:
            if pool is not None:
                pool.shutdown(wait=True, cancel_futures=True)

    def text_words(self, entry: FileEntry, text: str) -> WordStats:
        """The words of ``text``, the text :meth:`read_text` gave for ``entry``, counted for
        matching and ranking. Kept for the run while the text is kept, in the same cap."""
        kept = self._words.get(entry)
        if kept is not None:
            return kept
        words = word_stats(text)
        if isinstance(self._texts.get(entry), str):
            size = sys.getsizeof(words.counts) + sum(sys.getsizeof(w) for w in words.counts)
            if self._cached_text_bytes + size <= self.limits.max_cached_text_bytes:
                self._words[entry] = words
                self._cached_text_bytes += size
        return words

    def _pdf_text(self, entry: FileEntry) -> str:
        data = self.policy.read_bytes(entry, max_bytes=self.limits.pdf.max_pdf_bytes)
        if self._pdf is None:
            self._pdf = PdfExtractor(self.limits.pdf, monotonic=self.monotonic)
        return self._pdf.extract(data)

    def close(self) -> None:
        """Stop the PDF worker, if one was started. Searches can still run, but not on PDFs."""
        if self._pdf is not None:
            self._pdf.close()
            self._pdf = None

    def __enter__(self) -> "ToolContext":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    @property
    def cached_text_bytes(self) -> int:
        """Memory used by the text, and the words of each text, kept in this run."""
        return self._cached_text_bytes

    def record(self, entry: FileEntry) -> FileRecord:
        """Describe ``entry`` for output, registering its ID."""
        return FileRecord(
            file_id=self.files.register(entry),
            path=str(entry.path),
            name=entry.name,
            extension=extension_of(entry.path),
            size_bytes=entry.size_bytes,
            modified_at=self.clock.local_time(entry.modified_ns / 1_000_000_000),
        )


def extension_of(path: Path) -> str:
    return path.suffix[1:].lower()
