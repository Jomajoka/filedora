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


_PHOTO_EXTENSIONS = frozenset({"jpg", "jpeg", "png", "gif", "heic", "webp", "bmp", "tif", "tiff"})
_NOTE_EXTENSIONS = frozenset({"txt", "md"})
_SHEET_EXTENSIONS = frozenset({"xlsx", "xls", "csv", "ods"})

TYPE_WORDS: dict[str, frozenset[str]] = {
    "pdf": frozenset({"pdf"}),
    "pdfs": frozenset({"pdf"}),
    "photo": _PHOTO_EXTENSIONS,
    "photos": _PHOTO_EXTENSIONS,
    "picture": _PHOTO_EXTENSIONS,
    "pictures": _PHOTO_EXTENSIONS,
    "image": _PHOTO_EXTENSIONS,
    "images": _PHOTO_EXTENSIONS,
    "pic": _PHOTO_EXTENSIONS,
    "pics": _PHOTO_EXTENSIONS,
    "note": _NOTE_EXTENSIONS,
    "notes": _NOTE_EXTENSIONS,
    "text": _NOTE_EXTENSIONS,
    "markdown": frozenset({"md"}),
    "spreadsheet": _SHEET_EXTENSIONS,
    "spreadsheets": _SHEET_EXTENSIONS,
}
"""Words that name a kind of file, and the extensions they stand for."""


def type_hints(words: list[str]) -> frozenset[str]:
    """The file extensions that ``words`` (from :func:`query_words`) ask for, if any."""
    return frozenset().union(*(TYPE_WORDS.get(word, frozenset()) for word in words))
