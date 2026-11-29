"""Tests for deterministic text-search snippets."""

import pytest

from filedora.tools.snippets import Snippet, make_snippets


def test_matching_lines_have_one_based_line_numbers_and_are_stripped() -> None:
    assert make_snippets("  first match  \nno hit\n second MATCH ", ["match"]) == [
        Snippet(line_number=1, text="first match"),
        Snippet(line_number=3, text="second MATCH"),
    ]


def test_matching_is_case_insensitive_and_accepts_any_term() -> None:
    snippets = make_snippets("Alpha here\nBETA here\nnone", ["alpha", "beta"])
    assert [snippet.line_number for snippet in snippets] == [1, 2]


def test_returns_only_first_matches_in_file_order() -> None:
    text = "hit one\nhit two\nno\nhit three\nhit four"
    snippets = make_snippets(text, ["hit"])
    assert [snippet.line_number for snippet in snippets] == [1, 2, 4]


@pytest.mark.parametrize("separator", ["\n", "\r\n", "\r"])
def test_newline_styles_keep_consistent_line_numbers(separator: str) -> None:
    snippets = make_snippets(separator.join(["first", "match", "last"]), ["match"])
    assert snippets == [Snippet(line_number=2, text="match")]


def test_long_line_is_bounded_and_keeps_match_with_truncation_markers() -> None:
    line = "x" * 30 + "needle" + "y" * 30
    snippet = make_snippets(line, ["needle"], max_chars=20)[0]
    assert len(snippet.text) <= 20
    assert "needle" in snippet.text
    assert snippet.text.startswith("…")
    assert snippet.text.endswith("…")


@pytest.mark.parametrize("line", ["needle" + "x" * 30, "x" * 30 + "needle"])
def test_long_line_matches_at_start_or_end(line: str) -> None:
    snippet = make_snippets(line, ["needle"], max_chars=16)[0]
    assert "needle" in snippet.text
    assert len(snippet.text) <= 16


def test_empty_text_no_matches_and_empty_terms_return_empty_lists() -> None:
    assert make_snippets("", ["term"]) == []
    assert make_snippets("some text", ["missing"]) == []
    assert make_snippets("some text", ["", ""]) == []


def test_zero_max_snippets_returns_empty_list() -> None:
    assert make_snippets("hit", ["hit"], max_snippets=0) == []


@pytest.mark.parametrize("prefix", ["İ" * 30, "x" * 10 + "İ" * 20])
def test_window_keeps_match_after_characters_that_grow_when_lowercased(prefix: str) -> None:
    # "İ".lower() is two characters, so positions in line.lower() are not positions in line.
    snippet = make_snippets(prefix + "needle" + "x" * 30, ["needle"], max_chars=20)[0]
    assert "needle" in snippet.text
    assert len(snippet.text) <= 20


def test_window_keeps_a_match_that_contains_a_growing_character() -> None:
    snippet = make_snippets("x" * 40 + "İstanbul" + "y" * 40, ["i̇stanbul"], max_chars=20)[0]
    assert "İstanbul" in snippet.text
    assert len(snippet.text) <= 20
