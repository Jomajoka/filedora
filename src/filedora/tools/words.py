"""Whole-word matching for the keyword search: how names and text are split into words.

A query word matches a file when it equals one of the file's words, so "car" does not match
"carrot". Both sides go through the same steps:

1. Split on anything that is not a letter or digit ("offer-letter", "IMG_2041").
2. Inside a run of letters and digits, also split where the case or kind changes
   ("TaxReturn2025" gives "taxreturn2025", "tax", "return" and "2025"). The whole run is kept
   too, so a query typed as one word ("taxreturn") still matches.
3. Lowercase, then reduce common English plural endings (:func:`word_form`), so "invoices"
   matches "invoice" and "policies" matches "policy".

Words in scripts written without spaces (Chinese, Japanese, Thai and others) cannot be split
this way, so a query word containing them matches as a substring instead
(:func:`needs_substring`).
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from functools import lru_cache
from itertools import batched

_RUN = re.compile(r"[^\W_]+")

# Scripts usually written without spaces between words.
_NO_SPACE_RANGES: tuple[tuple[int, int], ...] = (
    (0x0E00, 0x0EFF),  # Thai, Lao
    (0x1000, 0x109F),  # Myanmar
    (0x1780, 0x17FF),  # Khmer
    (0x3040, 0x30FF),  # Hiragana, Katakana
    (0x31F0, 0x31FF),  # Katakana phonetic extensions
    (0x3400, 0x4DBF),  # CJK extension A
    (0x4E00, 0x9FFF),  # CJK unified ideographs
    (0xF900, 0xFAFF),  # CJK compatibility ideographs
    (0x20000, 0x323AF),  # CJK extensions B to H
)

# Words that end in "s" but are not plurals, and short words a rule would damage.
_KEEP = frozenset({"news", "series", "species", "always", "perhaps", "yes", "his", "this"})


def needs_substring(word: str) -> bool:
    """True when ``word`` has a letter from a script written without spaces."""
    return any(start <= ord(char) <= end for char in word for start, end in _NO_SPACE_RANGES)


@lru_cache(maxsize=1 << 16)  # The same words recur across files; at most a few MiB.
def word_form(word: str) -> str:
    """The form of a lowercase ``word`` used for matching: common English plurals reduced.

    Deliberately small: only plural endings, only ASCII letters, and words of four letters or
    more. "-ing" and "-ed" are left alone because removing them often changes the meaning.
    Both a word and its plural give the same form ("story" and "stories" give "stori"), which
    need not be a real word.
    """
    if len(word) < 4 or not word.isascii() or not word.isalpha() or word in _KEEP:
        return word
    if word.endswith("sses"):
        word = word[:-2]
    elif word.endswith("ies"):
        word = word[:-3] + "y"
    elif word.endswith(("ches", "shes", "xes")):
        word = word[:-2]
    elif word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    if len(word) >= 4 and word.endswith("y"):
        word = word[:-1] + "i"
    if len(word) >= 5 and word.endswith("e"):
        word = word[:-1]
    return word


def _parts(run: str) -> Iterator[str]:
    """Split a run of letters and digits where case or kind changes.

    "TaxReturn2025" gives "Tax", "Return", "2025"; "XMLFile" gives "XML", "File".
    """
    start = 0
    for i in range(1, len(run)):
        before, here = run[i - 1], run[i]
        after = run[i + 1] if i + 1 < len(run) else ""
        if (
            (before.islower() and here.isupper())
            or (before.isdigit() != here.isdigit())
            or (before.isupper() and here.isupper() and after.islower())
        ):
            yield run[start:i]
            start = i
    yield run[start:]


def _one_part(run: str) -> bool:
    """True when :func:`_parts` would not split ``run``: a quick check in C for common words.

    All digits, or all letters in one case pattern (lowercase, UPPERCASE or Capitalized).
    """
    return run.isdigit() or (
        run.isalpha() and (run.islower() or run.isupper() or run[1:].islower())
    )


def _split_parts(run: str) -> list[str]:
    """Only the extra parts to emit alongside a whole run."""
    if _one_part(run):
        return []
    pieces = list(_parts(run))
    return pieces if len(pieces) > 1 else []


def word_spans(text: str) -> Iterator[tuple[int, int, str]]:
    """Every word in ``text``: its start, end and matching form. Whole runs come first."""
    for match in _RUN.finditer(text):
        run = match.group()
        yield match.start(), match.end(), word_form(run.lower())
        offset = match.start()
        for piece in _split_parts(run):
            yield offset, offset + len(piece), word_form(piece.lower())
            offset += len(piece)


def words_of(text: str) -> frozenset[str]:
    """The matching forms of every word in ``text``."""
    return frozenset(form for _, _, form in word_spans(unicodedata.normalize("NFC", text)))


@dataclass(frozen=True)
class WordStats:
    """What ranking needs from a text: how often each form appears, and the text's length."""

    counts: Mapping[str, int]
    """Occurrences of each matching form, whole runs and their parts (see :func:`word_spans`)."""
    length: int
    """Words in the text, counting each run of letters and digits once."""


def word_stats(text: str) -> WordStats:
    """Count the matching forms in ``text``, for ranking."""
    text = unicodedata.normalize("NFC", text)
    # Split each distinct spelling once per batch. Bound temporary storage even
    # for files full of unique IDs. Case matters here (XMLFile vs xmlfile).
    runs = (match.group() for match in _RUN.finditer(text))
    length = 0
    counts: Counter[str] = Counter()
    for batch in batched(runs, 1024):
        length += len(batch)
        for run, frequency in Counter(batch).items():
            counts[word_form(run.lower())] += frequency
            for piece in _split_parts(run):
                counts[word_form(piece.lower())] += frequency
    return WordStats(counts=counts, length=length)


class WordMatcher:
    """Matches search terms against names and text.

    A term is a query word or, from the model, a short phrase. A phrase matches when every one
    of its words is found, in any order. A term with letters from a script written without
    spaces matches as a substring instead, ignoring case.
    """

    def __init__(self, terms: list[str]) -> None:
        self._forms: dict[str, frozenset[str]] = {}
        self._substrings: dict[str, str] = {}
        for term in terms:
            lowered = unicodedata.normalize("NFC", term).lower()
            if needs_substring(lowered):
                self._substrings[term] = lowered.strip()
            elif forms := frozenset(word_form(run) for run in _RUN.findall(lowered)):
                self._forms[term] = forms

    def found(self, words: frozenset[str], text: str) -> set[str]:
        """The terms found: by form in ``words`` (from :func:`words_of`), or, for scripts
        written without spaces, as substrings of ``text``."""
        found = {term for term, forms in self._forms.items() if forms <= words}
        if self._substrings:
            lowered = unicodedata.normalize("NFC", text).lower()
            found.update(term for term, sub in self._substrings.items() if sub in lowered)
        return found

    def counts(self, stats: WordStats, text: str) -> dict[str, int]:
        """How often each term found in ``text`` appears in it (``stats`` is its
        :func:`word_stats`). A phrase counts as often as its rarest word."""
        found = {}
        for term, forms in self._forms.items():
            if count := min(stats.counts.get(form, 0) for form in forms):
                found[term] = count
        if self._substrings:
            lowered = unicodedata.normalize("NFC", text).lower()
            for term, sub in self._substrings.items():
                if count := lowered.count(sub):
                    found[term] = count
        return found

    def span(self, line: str, terms: set[str]) -> tuple[int, int] | None:
        """Where the first word of any of ``terms`` appears in ``line``, if one does."""
        forms = set().union(*(self._forms[term] for term in terms if term in self._forms))
        best: tuple[int, int] | None = None
        for start, end, form in word_spans(line):
            if form in forms:
                best = (start, end)
                break
        if not self._substrings:
            return best
        lowered = line.lower()
        if len(lowered) == len(line):  # Positions in the lowercased line are valid in ``line``.
            for term in terms:
                sub = self._substrings.get(term)
                position = lowered.find(sub) if sub else -1
                if position >= 0 and (best is None or position < best[0]):
                    best = (position, position + len(sub or ""))
        return best
