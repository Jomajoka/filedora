"""Deterministic query words for the model-free search baseline."""

import re
import unicodedata

STOP_WORDS: frozenset[str] = frozenset(
    [
        "a",
        "an",
        "the",
        "i",
        "my",
        "me",
        "you",
        "your",
        "we",
        "our",
        "it",
        "its",
        "this",
        "that",
        "these",
        "those",
        "and",
        "or",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "from",
        "with",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "find",
        "show",
        "get",
        "search",
        "look",
        "please",
        "can",
        "could",
        # Fragments left by contractions and possessives ("anna's", "don't", "i'm").
        # Single letters would otherwise match almost every file name as substrings.
        "s",
        "t",
        "m",
        "d",
        "re",
        "ve",
        "ll",
    ]
)


def query_words(query: str) -> list[str]:
    """Return unique lowercase alphanumeric words in their original order.

    The query is NFC-normalized first, so an accent stored as a separate combining mark
    (common in macOS file names) stays part of its word.
    """
    text = unicodedata.normalize("NFC", query.lower())
    return list(
        dict.fromkeys(word for word in re.findall(r"[^\W_]+", text) if word not in STOP_WORDS)
    )
