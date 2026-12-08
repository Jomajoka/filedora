"""Tiny generated PDFs for tests. Invented text only; nothing is read from real files."""

import io
import re

from pypdf import PdfWriter

_SAFE_TEXT = re.compile(r"[A-Za-z0-9 .,:;'!?-]*")


def make_pdf(pages: list[list[str]]) -> bytes:
    """A valid PDF with one page per item, each page showing its lines of text.

    An empty list of lines makes a page with no text, like a scanned image.
    """
    objects: list[bytes] = [b"", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids: list[str] = []
    for lines in pages:
        content = _content_stream(lines)
        objects.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
        contents_number = len(objects)
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % contents_number
        )
        kids.append(f"{len(objects)} 0 R")
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (
        " ".join(kids).encode(),
        len(kids),
    )

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % number + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for offset in offsets:
        out.write(b"%010d 00000 n \n" % offset)
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\n" % (len(objects) + 1))
    out.write(b"startxref\n%d\n%%%%EOF\n" % xref)
    return out.getvalue()


def encrypt_pdf(data: bytes, user_password: str) -> bytes:
    """``data`` encrypted with RC4 (which pypdf handles without extra libraries)."""
    writer = PdfWriter(clone_from=io.BytesIO(data))
    writer.encrypt(user_password, owner_password="invented-owner", algorithm="RC4-128")  # noqa: S106
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _content_stream(lines: list[str]) -> bytes:
    if not lines:
        return b""
    parts = ["BT /F1 12 Tf 72 720 Td 14 TL"]
    for line in lines:
        if not _SAFE_TEXT.fullmatch(line):
            raise ValueError(f"use plain letters, digits and punctuation only: {line!r}")
        parts.append(f"({line}) Tj T*")
    parts.append("ET")
    return " ".join(parts).encode("ascii")
