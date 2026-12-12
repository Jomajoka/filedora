"""The keyword-search baseline behind ``filedora search``, with no model.

The query is split into words with :func:`query_words` (stop words dropped). A file matches a
word when the word is one of the words of its name or (for ``.txt``, ``.md`` and ``.pdf`` files)
of its text: whole words, ignoring case and common plural endings, so "car" does not match
"carrot" but "invoice" matches "Invoices" (see :mod:`filedora.tools.words`). Files are ranked by
BM25 (:func:`_score`): rare words count more than common ones, repeats count less and less, long
texts are held back, a word in the name counts as much as many in the text, and files matching
more of the words rank higher. Equal scores go newest first, then by path.

``dates`` (from :func:`filedora.tools.dates.parse_dates`) puts files modified in that range
first, and ``types`` (extensions, from :func:`filedora.tools.query.type_hints`) puts files of
those types next, without dropping the others. If no file has any of the words, the files
modified in the range are listed instead, newest first: that is how a question like "what did I
save yesterday" finds anything.
"""

import math
import os
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from functools import partial

from filedora.policy.access import FileEntry, FileSkipped
from filedora.tools.context import ToolContext, extension_of
from filedora.tools.dates import DateRange
from filedora.tools.schemas import TEXT_EXTENSIONS
from filedora.tools.snippets import Snippet, make_snippets
from filedora.tools.words import WordMatcher, words_of
from filedora.types import MatchedOn, SearchHit, SearchResponse

# BM25 settings: the usual starting values. Tune them only against the development tasks.
K1 = 1.2
"""How fast repeats stop adding: a word found 50 times scores well under 50 times once."""
B = 0.75
"""How much a long text is held back: 0 ignores length, 1 scales fully by it."""
NAME_WEIGHT = K1 + 1
"""What a word in the file name adds: as much as the word repeated many times in the text."""


@dataclass
class _Match:
    entry: FileEntry
    in_name: set[str]
    text_counts: dict[str, int]
    length: int
    matched_on: tuple[MatchedOn, ...]
    snippets: tuple[Snippet, ...]
    score: float = 0.0


def keyword_search(
    ctx: ToolContext,
    words: list[str],
    dates: DateRange | None = None,
    types: frozenset[str] = frozenset(),
) -> SearchResponse:
    """Rank the approved files by BM25 over ``words`` (see :func:`_score`).

    Files in ``dates`` come first, then files whose extension is in ``types``; equal scores go
    newest first, then by path.
    """
    scan = ctx.scan()
    skipped = Counter(scan.skipped)
    timed_out = scan.timed_out
    matcher = WordMatcher(words)

    found: list[_Match] = []
    in_dates: set[FileEntry] = set()
    examined = 0
    total_length = 0
    texts = 0
    with closing(ctx.read_texts(scan.entries, TEXT_EXTENSIONS)) as read:
        for entry, content in read:
            if ctx.deadline is not None and ctx.monotonic() >= ctx.deadline:
                timed_out = True
                break
            examined += 1
            if dates is not None and _modified_day(ctx, entry) in dates:
                in_dates.add(entry)
            in_name = matcher.found(words_of(entry.name), entry.name)
            text_counts: dict[str, int] = {}
            length = 0
            text = ""
            if isinstance(content, FileSkipped):
                skipped[content.reason] += 1
            elif content is not None:
                text = content
                stats = ctx.text_words(entry, text)
                text_counts = matcher.counts(stats, text)
                length = stats.length
                total_length += length
                texts += 1
            if not in_name and not text_counts:
                continue
            in_text = set(text_counts)
            matched_on: tuple[MatchedOn, ...] = (
                *(("name",) if in_name else ()),
                *(("text",) if in_text else ()),
            )
            # Keep only the snippets, not the whole text, for every file that matched.
            snippets = make_snippets(
                text,
                sorted(in_text),
                max_snippets=ctx.limits.max_snippets,
                max_chars=ctx.limits.max_snippet_chars,
                find=partial(matcher.span, terms=in_text),
            )
            found.append(_Match(entry, in_name, text_counts, length, matched_on, tuple(snippets)))
    if examined < len(scan.entries):
        timed_out = True  # The deadline passed before every file was examined.

    _score(found, examined, total_length / texts if texts else 0.0, len(words))
    found.sort(
        key=lambda match: (
            match.entry not in in_dates if dates is not None else False,
            extension_of(match.entry.path) not in types if types else False,
            -round(match.score, 9),  # Rounded: equal scores must not differ by float noise.
            -match.entry.modified_ns,
            os.path.normcase(str(match.entry.path)),
        )
    )
    if dates is not None and not found:
        # No file has any of the words: list what was modified in the range instead.
        found = [
            _Match(entry, set(), {}, 0, (), ())
            for entry in sorted(
                in_dates, key=lambda e: (-e.modified_ns, os.path.normcase(str(e.path)))
            )
        ]
    limit = ctx.limits.max_results
    hits = tuple(
        SearchHit(file=ctx.record(m.entry), matched_on=m.matched_on, snippets=m.snippets)
        for m in found[:limit]
    )
    return SearchResponse(
        hits=hits,
        truncated=len(found) > limit or scan.truncated or timed_out,
        skipped_counts={reason.value: count for reason, count in sorted(skipped.items())},
    )


def _score(found: list[_Match], examined: int, average_length: float, query_terms: int) -> None:
    """Set each match's BM25 score.

    A word's weight (IDF) is higher the fewer of the ``examined`` files contain it, in name or
    text. In the text, repeats add less and less (``K1``) and long texts are held back
    (``B``, against ``average_length``); a word in the name adds ``NAME_WEIGHT``.
    """
    files_with: Counter[str] = Counter()
    for match in found:
        files_with.update(match.in_name | set(match.text_counts))
    for match in found:
        norm = 1 - B + B * (match.length / average_length) if average_length else 1.0
        score = 0.0
        for term in match.in_name | set(match.text_counts):
            df = files_with[term]
            idf = math.log(1 + (examined - df + 0.5) / (df + 0.5))
            tf = match.text_counts.get(term, 0)
            text_part = tf * (K1 + 1) / (tf + K1 * norm) if tf else 0.0
            name_part = NAME_WEIGHT if term in match.in_name else 0.0
            score += idf * (text_part + name_part)
        match.score = score * len(match.in_name | set(match.text_counts)) / max(1, query_terms)


def _modified_day(ctx: ToolContext, entry: FileEntry) -> date:
    return ctx.clock.local_time(entry.modified_ns / 1_000_000_000).date()
