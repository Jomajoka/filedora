"""Word extraction for the offline keyword-search baseline."""

import pytest

from filedora.tools.query import STOP_WORDS, TYPE_WORDS, query_words, type_hints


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
        # Contraction and possessive fragments are dropped.
        ("find anna's notes", ["anna", "notes"]),
        (
            "I'm sure we don't need Ravi's old drafts",
            ["sure", "don", "need", "ravi", "old", "drafts"],
        ),
        ("you're right, I've done it, we'll see, I'd check", ["right", "done", "see", "check"]),
        # Decomposed accents (e + U+0301) are normalized and stay part of the word.
        ("cafe\u0301 menu", ["caf\u00e9", "menu"]),
        ("caf\u00e9 cafe\u0301", ["caf\u00e9"]),
    ],
)
def test_query_words(query: str, expected: list[str]) -> None:
    assert query_words(query) == expected


def test_stop_words_are_immutable() -> None:
    assert isinstance(STOP_WORDS, frozenset)


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        (["trip", "photos"], {"jpg", "png"}),
        (["lisbon", "ticket", "pdf"], {"pdf"}),
        (["meeting", "notes"], {"txt", "md"}),
        (["budget", "spreadsheet"], {"csv", "xlsx"}),
    ],
)
def test_type_words_name_extensions(words: list[str], expected: set[str]) -> None:
    assert expected <= type_hints(words)


def test_no_type_words_means_no_types() -> None:
    assert type_hints(["budget", "lisbon"]) == frozenset()
    assert type_hints([]) == frozenset()


def test_type_words_and_extensions_are_lowercase() -> None:
    for word, extensions in TYPE_WORDS.items():
        assert word == word.lower()
        assert all(ext == ext.lower() and not ext.startswith(".") for ext in extensions)
