"""Deterministic query words for the model-free search baseline."""

import re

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
    ]
)


def query_words(query: str) -> list[str]:
    """Return unique lowercase alphanumeric words in their original order."""
    return list(
        dict.fromkeys(
            word for word in re.findall(r"[^\W_]+", query.lower()) if word not in STOP_WORDS
        )
    )
