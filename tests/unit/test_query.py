"""Word extraction for the offline keyword-search baseline."""

import pytest

from filedora.tools.query import STOP_WORDS, query_words


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        (
            "find the internship notes I edited last month",
            ["internship", "notes", "edited", "last", "month"],
        ),
        ("", []),
        ("the a I my find show get search look me", []),
        (
            "Notes, invoices; report_2026-final.pdf!",
            ["notes", "invoices", "report", "2026", "final", "pdf"],
        ),
        ("Notes notes REPORT notes report", ["notes", "report"]),
        ("CAFÉ 日本語 café", ["café", "日本語"]),
        (
            "last month yesterday today tomorrow 2026",
            ["last", "month", "yesterday", "today", "tomorrow", "2026"],
        ),
        (" \t -- ...", []),
        ("a\nreport\tand\nan\tinvoice", ["report", "invoice"]),
    ],
)
def test_query_words(query: str, expected: list[str]) -> None:
    assert query_words(query) == expected


def test_stop_words_are_immutable() -> None:
    assert isinstance(STOP_WORDS, frozenset)
