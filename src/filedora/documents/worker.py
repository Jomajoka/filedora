"""The PDF worker process: turns PDF bytes into text, one request at a time.

Run by :class:`filedora.documents.pdf.PdfExtractor` as::

    python -I -m filedora.documents.worker MAX_PDF_BYTES MAX_TEXT_BYTES MEMORY_LIMIT_BYTES

The worker never receives a path and opens no files: each request is the content of one PDF,
read by the file policy in the main process. Isolated mode (``-I``) keeps the current folder and
``PYTHON*`` environment variables off the import path.

Messages on stdin and stdout are a 4-byte big-endian length followed by that many bytes. The
worker first sends ``ready``. Each reply is a status word, a newline and the text in UTF-8:
``ok`` with the text, or ``encrypted``, ``no_text``, ``too_large`` or ``parse_failed`` with no
text. On Linux the worker limits its own memory before loading the PDF library. Its stderr is
discarded by the main process, so library warnings cannot carry text anywhere.
"""

import io
import re
import struct
import sys
from typing import IO

STATUSES = frozenset({"ok", "encrypted", "no_text", "too_large", "parse_failed"})
_HEADER = struct.Struct(">I")
_SURROGATES = re.compile(f"[{chr(0xD800)}-{chr(0xDFFF)}]")
_REPLACEMENT = chr(0xFFFD)


def extract_pdf_text(data: bytes, max_text_bytes: int) -> tuple[str, str]:
    """``("ok", text)``, or a status saying why there is no text.

    Text longer than ``max_text_bytes`` in UTF-8 is ``too_large``: no partial text is returned,
    so a search never looks complete when it is not. A PDF that needs a password, or a kind of
    encryption that needs another library, is ``encrypted``. Any other failure, including
    running out of memory, is ``parse_failed``.
    """
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                if not reader.decrypt(""):
                    return "encrypted", ""
            except Exception:
                return "encrypted", ""
        pages: list[str] = []
        size = 0
        for page in reader.pages:
            text = page.extract_text() or ""
            size += len(text.encode("utf-8", "replace")) + (1 if pages else 0)
            if size > max_text_bytes:
                return "too_large", ""
            pages.append(text)
    except Exception:
        return "parse_failed", ""
    text = "\n".join(pages)
    if not text.strip():
        return "no_text", ""
    return "ok", text


def encode_reply(status: str, text: str) -> bytes:
    """A reply message body. Lone surrogates, which UTF-8 cannot hold, become U+FFFD."""
    if status not in STATUSES:
        raise ValueError(f"unknown status: {status}")
    return status.encode("ascii") + b"\n" + _SURROGATES.sub(_REPLACEMENT, text).encode("utf-8")


def decode_reply(payload: bytes) -> tuple[str, str]:
    """The status and text of a reply. Raises ``ValueError`` for anything malformed."""
    status, newline, body = payload.partition(b"\n")
    if not newline:
        raise ValueError("reply has no status line")
    name = status.decode("ascii", "replace")
    if name not in STATUSES:
        raise ValueError("reply has an unknown status")
    return name, body.decode("utf-8")


def write_message(stream: IO[bytes], payload: bytes) -> None:
    stream.write(_HEADER.pack(len(payload)) + payload)
    stream.flush()


def read_message(stream: IO[bytes], *, max_bytes: int) -> bytes | None:
    """The next message, or ``None`` if the stream ended cleanly before one started.

    Raises ``ValueError`` for a message over ``max_bytes`` or a stream that ends mid-message.
    """
    header = _read_exact(stream, _HEADER.size, allow_empty=True)
    if header is None:
        return None
    (length,) = _HEADER.unpack(header)
    if length > max_bytes:
        raise ValueError("message too large")
    body = _read_exact(stream, length, allow_empty=False)
    assert body is not None  # noqa: S101 - allow_empty=False never returns None
    return body


def _read_exact(stream: IO[bytes], size: int, *, allow_empty: bool) -> bytes | None:
    chunks: list[bytes] = []
    remaining = size
    while remaining:
        chunk = stream.read(remaining)
        if not chunk:
            if allow_empty and remaining == size:
                return None
            raise ValueError("stream ended inside a message")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _limit_memory(max_bytes: int) -> None:
    if sys.platform == "linux" and max_bytes > 0:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (max_bytes, max_bytes))


def main(argv: list[str] | None = None) -> int:
    max_pdf_bytes, max_text_bytes, memory_limit = (int(a) for a in (argv or sys.argv)[1:4])
    _limit_memory(memory_limit)
    import pypdf  # noqa: F401 - load the library before saying ready

    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    write_message(stdout, b"ready")
    while True:
        data = read_message(stdin, max_bytes=max_pdf_bytes)
        if data is None:
            return 0
        status, text = extract_pdf_text(data, max_text_bytes)
        write_message(stdout, encode_reply(status, text))


if __name__ == "__main__":
    raise SystemExit(main())
