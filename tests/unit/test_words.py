"""Whole-word matching: splitting names and text into words, plural forms and phrases."""

import random
import re
from collections import Counter

import pytest

from filedora.tools.words import (
    WordMatcher,
    needs_substring,
    word_form,
    word_spans,
    word_stats,
    words_of,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("offer-letter.pdf", {"offer", "letter", "pdf"}),
        ("IMG_2041.jpg", {"img", "2041", "jpg"}),
        ("TaxReturn2025.txt", {"taxreturn2025", "tax", "return", "2025", "txt"}),
        ("XMLFile", {word_form("xmlfile"), "xml", "file"}),
        ("report v2", {"report", "v2", "v", "2"}),
        ("Café menu", {"café", "menu"}),
    ],
)
def test_words_are_split_on_separators_case_and_digits(text: str, expected: set[str]) -> None:
    assert words_of(text) == frozenset(expected)


def test_accent_as_a_separate_mark_is_the_same_word() -> None:
    assert words_of("Café") == words_of("Café")


@pytest.mark.parametrize(
    ("plural", "single"),
    [
        ("invoices", "invoice"),
        ("photos", "photo"),
        ("recipes", "recipe"),
        ("mentions", "mention"),
        ("stories", "story"),
        ("policies", "policy"),
        ("classes", "class"),
        ("boxes", "box"),
        ("matches", "match"),
        ("wishes", "wish"),
        ("caches", "cache"),
        ("movies", "movie"),
        ("sizes", "size"),
        ("notes", "note"),
        ("keys", "key"),
    ],
)
def test_plural_and_singular_have_the_same_form(plural: str, single: str) -> None:
    assert word_form(plural) == word_form(single)


@pytest.mark.parametrize(
    "word",
    ["status", "analysis", "glass", "address", "news", "series", "bus", "is", "this", "2025"],
)
def test_words_that_only_look_plural_are_kept(word: str) -> None:
    assert word_form(word) == word


@pytest.mark.parametrize(("a", "b"), [("car", "carrot"), ("not", "note"), ("new", "renewal")])
def test_different_words_stay_different(a: str, b: str) -> None:
    assert word_form(a) not in words_of(b)


def test_endings_like_ing_and_ed_are_left_alone() -> None:
    assert word_form("meeting") != word_form("meet")
    assert word_form("used") != word_form("use")


def test_other_scripts_are_not_reduced() -> None:
    assert word_form("pâtés") == "pâtés"


@pytest.mark.parametrize("word", ["報告", "かな", "カナ", "ภาษา", "報告書2025"])
def test_scripts_without_spaces_need_substrings(word: str) -> None:
    assert needs_substring(word)


@pytest.mark.parametrize("word", ["report", "café", "отчёт", "تقرير", "보고서"])
def test_scripts_with_spaces_use_whole_words(word: str) -> None:
    assert not needs_substring(word)


def test_matcher_finds_whole_words_only() -> None:
    matcher = WordMatcher(["car", "invoices"])
    text = "Carrot soup. Invoice 12."
    assert matcher.found(words_of(text), text) == {"invoices"}


def test_phrase_needs_all_its_words_in_any_order() -> None:
    matcher = WordMatcher(["Offer Letter"])
    assert matcher.found(words_of("the letter with the offer"), "") == {"Offer Letter"}
    assert matcher.found(words_of("an offer"), "") == set()


def test_terms_without_spaces_match_inside_text() -> None:
    matcher = WordMatcher(["報告"])
    text = "今月の報告書です"
    assert matcher.found(words_of(text), text) == {"報告"}
    assert matcher.found(words_of("会議"), "会議") == set()


def test_terms_with_no_words_match_nothing() -> None:
    matcher = WordMatcher(["", " - "])
    assert matcher.found(words_of("anything at all"), "anything at all") == set()


def test_span_points_at_the_whole_word() -> None:
    matcher = WordMatcher(["car"])
    line = "carrot cake, then the car wash"
    start, end = matcher.span(line, {"car"}) or (0, 0)
    assert line[start:end] == "car"
    assert start == line.index(" car ") + 1


def test_span_finds_substring_terms_and_the_earliest_match() -> None:
    matcher = WordMatcher(["報告", "plan"])
    line = "Plans: 報告"
    start, end = matcher.span(line, {"報告", "plan"}) or (0, 0)
    assert line[start:end] == "Plans"
    assert matcher.span("nothing here", {"plan"}) is None


def _reference_spans(text: str) -> list[tuple[int, int, str]]:
    """Word splitting as it was before the quick path: a character loop over every run."""
    spans = []
    for match in re.finditer(r"[^\W_]+", text):
        run = match.group()
        spans.append((match.start(), match.end(), word_form(run.lower())))
        pieces, start = [], 0
        for i in range(1, len(run)):
            before, here = run[i - 1], run[i]
            after = run[i + 1] if i + 1 < len(run) else ""
            if (
                (before.islower() and here.isupper())
                or (before.isdigit() != here.isdigit())
                or (before.isupper() and here.isupper() and after.islower())
            ):
                pieces.append(run[start:i])
                start = i
        pieces.append(run[start:])
        if len(pieces) > 1:
            offset = match.start()
            for piece in pieces:
                spans.append((offset, offset + len(piece), word_form(piece.lower())))
                offset += len(piece)
    return spans


@pytest.mark.parametrize("text", ["", "XMLFile xmlfile XMLFile v2v2 policies policy " * 400])
def test_ranking_counts_match_spans_across_batches(text: str) -> None:
    stats = word_stats(text)
    assert stats.length == len(text.split())
    assert stats.counts == Counter(form for _, _, form in _reference_spans(text))


def test_quick_splitting_gives_the_same_words_as_the_character_loop() -> None:
    rng = random.Random(7)  # noqa: S311 - test strings, not security
    alphabet = "abcXYZ019éÉßİǅ\u03a3\u03c3жЖ報カ́²_- .abcdefABC"
    texts = ["".join(rng.choice(alphabet) for _ in range(rng.randint(0, 30))) for _ in range(5000)]
    texts += ["TaxReturn2025", "XMLFile", "IMG_2041", "Café", "ǅungla", "MeetingNotes v2", "報告書"]
    for text in texts:
        assert list(word_spans(text)) == _reference_spans(text), text
