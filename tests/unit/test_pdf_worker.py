"""Extracting text from PDF bytes, and the worker's message format, run in this process.

The worker process itself, with its time and memory limits, is tested in
``tests/security/test_pdf_extraction.py``.
"""

import io

import pytest
from pypdf import PdfReader
from pypdf.errors import DependencyError

from filedora.documents.worker import (
    decode_reply,
    encode_reply,
    extract_pdf_text,
    read_message,
    write_message,
)
from tests.pdfs import encrypt_pdf, make_pdf

LIMIT = 1024 * 1024


def test_extracts_text_from_every_page() -> None:
    data = make_pdf([["Offer letter", "Pleased to confirm your placement."], ["Second page"]])
    status, text = extract_pdf_text(data, LIMIT)
    assert status == "ok"
    assert "Pleased to confirm your placement." in text
    assert "Second page" in text
    assert text.index("Offer letter") < text.index("Second page")


def test_pages_without_text_are_no_text() -> None:
    assert extract_pdf_text(make_pdf([[], []]), LIMIT) == ("no_text", "")


def test_some_empty_pages_are_fine() -> None:
    status, text = extract_pdf_text(make_pdf([[], ["Only this page"]]), LIMIT)
    assert status == "ok"
    assert text.strip() == "Only this page"


def test_password_protected_pdf_is_encrypted() -> None:
    data = encrypt_pdf(make_pdf([["Hidden budget"]]), "secret")
    assert extract_pdf_text(data, LIMIT) == ("encrypted", "")


def test_pdf_with_an_empty_password_is_read() -> None:
    # "Permissions only" PDFs open in any viewer without a password.
    data = encrypt_pdf(make_pdf([["Open budget"]]), "")
    status, text = extract_pdf_text(data, LIMIT)
    assert status == "ok"
    assert "Open budget" in text


def test_encryption_needing_another_library_is_encrypted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # AES needs the "cryptography" package, which FileDora does not install.
    def needs_cryptography(self: PdfReader, password: str | bytes) -> None:
        raise DependencyError("cryptography>=3.1 is required for AES algorithm")

    monkeypatch.setattr(PdfReader, "decrypt", needs_cryptography)
    data = encrypt_pdf(make_pdf([["Hidden budget"]]), "")
    assert extract_pdf_text(data, LIMIT) == ("encrypted", "")


def test_text_over_the_limit_is_too_large() -> None:
    data = make_pdf([["A line of invented text for the size limit."] * 40] * 5)
    status, text = extract_pdf_text(data, LIMIT)
    assert status == "ok"
    size = len(text.encode("utf-8"))
    assert extract_pdf_text(data, size) == ("ok", text)
    assert extract_pdf_text(data, size - 1) == ("too_large", "")


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"not a pdf at all",
        b"%PDF-1.4\n%%EOF\n",
        b"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 9 0 R >> endobj\ntrailer << /Root 1 0 R >>\n",
        bytes(range(256)) * 50,
    ],
)
def test_malformed_input_is_parse_failed_or_no_text(data: bytes) -> None:
    status, text = extract_pdf_text(data, LIMIT)
    assert (status, text) in {("parse_failed", ""), ("no_text", "")}


def test_truncated_pdf_never_raises() -> None:
    data = make_pdf([["Truncated budget note"]] * 3)
    for cut in (10, len(data) // 3, len(data) // 2, len(data) - 20):
        status, _ = extract_pdf_text(data[:cut], LIMIT)
        assert status in {"ok", "no_text", "parse_failed"}


def test_messages_round_trip() -> None:
    stream = io.BytesIO()
    write_message(stream, b"first")
    write_message(stream, b"")
    write_message(stream, b"\x00" * 10)
    stream.seek(0)
    assert read_message(stream, max_bytes=100) == b"first"
    assert read_message(stream, max_bytes=100) == b""
    assert read_message(stream, max_bytes=100) == b"\x00" * 10
    assert read_message(stream, max_bytes=100) is None


def test_message_over_the_limit_is_refused() -> None:
    stream = io.BytesIO()
    write_message(stream, b"x" * 11)
    stream.seek(0)
    with pytest.raises(ValueError, match="too large"):
        read_message(stream, max_bytes=10)


def test_truncated_message_is_refused() -> None:
    stream = io.BytesIO()
    write_message(stream, b"0123456789")
    stream = io.BytesIO(stream.getvalue()[:-3])
    with pytest.raises(ValueError, match="ended"):
        read_message(stream, max_bytes=100)


def test_replies_round_trip_and_replace_unencodable_text() -> None:
    assert decode_reply(encode_reply("ok", "Budget café")) == ("ok", "Budget café")
    assert decode_reply(encode_reply("encrypted", "")) == ("encrypted", "")
    lone_surrogate = "a" + chr(0xD800) + "b"
    assert decode_reply(encode_reply("ok", lone_surrogate)) == ("ok", "a" + chr(0xFFFD) + "b")


@pytest.mark.parametrize("payload", [b"", b"no-newline", b"bogus\ntext", b"\xff\xfe\n"])
def test_bad_replies_are_refused(payload: bytes) -> None:
    with pytest.raises(ValueError):
        decode_reply(payload)
