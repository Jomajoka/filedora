"""The keyword-search baseline behind ``filedora search``, with no model.

The query is split into words with :func:`query_words` (stop words dropped). A file matches a
word when the word is one of the words of its name or (for ``.txt``, ``.md`` and ``.pdf`` files)
of its text: whole words, ignoring case and common plural endings, so "car" does not match
"carrot" but "invoice" matches "Invoices" (see :mod:`filedora.tools.words`). Files are ranked by
how many distinct words they match, then newest first, then path.

``dates`` (from :func:`filedora.tools.dates.parse_dates`) puts files modified in that range
first, and ``types`` (extensions, from :func:`filedora.tools.query.type_hints`) puts files of
those types next, without dropping the others. If no file has any of the words, the files
modified in the range are listed instead, newest first: that is how a question like "what did I
save yesterday" finds anything.
"""

import os
from collections import Counter
from datetime import date
from functools import partial

from filedora.policy.access import FileEntry, FileSkipped
from filedora.tools.context import ToolContext, extension_of
from filedora.tools.dates import DateRange
from filedora.tools.schemas import TEXT_EXTENSIONS
from filedora.tools.snippets import Snippet, make_snippets
from filedora.tools.words import WordMatcher, words_of
from filedora.types import MatchedOn, SearchHit, SearchResponse


def keyword_search(
    ctx: ToolContext,
    words: list[str],
    dates: DateRange | None = None,
    types: frozenset[str] = frozenset(),
) -> SearchResponse:
    """Rank the approved files by how many distinct ``words`` they contain.

    Files in ``dates`` come first, then files whose extension is in ``types``.
    """
    scan = ctx.scan()
    skipped = Counter(scan.skipped)
    timed_out = scan.timed_out
    matcher = WordMatcher(words)

    found: list[tuple[int, FileEntry, tuple[MatchedOn, ...], tuple[Snippet, ...]]] = []
    in_dates: set[FileEntry] = set()
    for entry in scan.entries:
        if ctx.deadline is not None and ctx.monotonic() >= ctx.deadline:
            timed_out = True
            break
        if dates is not None and _modified_day(ctx, entry) in dates:
            in_dates.add(entry)
        in_name = matcher.found(words_of(entry.name), entry.name)
        in_text: set[str] = set()
        text = ""
        if extension_of(entry.path) in TEXT_EXTENSIONS:
            try:
                text = ctx.read_text(entry)
            except FileSkipped as e:
                skipped[e.reason] += 1
            else:
                in_text = matcher.found(ctx.text_words(entry, text), text)
        matched = in_name | in_text
        if not matched:
            continue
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
        found.append((len(matched), entry, matched_on, tuple(snippets)))

    found.sort(
        key=lambda item: (
            item[1] not in in_dates if dates is not None else False,
            extension_of(item[1].path) not in types if types else False,
            -item[0],
            -item[1].modified_ns,
            os.path.normcase(str(item[1].path)),
        )
    )
    if dates is not None and not found:
        # No file has any of the words: list what was modified in the range instead.
        found = [
            (0, entry, (), ())
            for entry in sorted(
                in_dates, key=lambda e: (-e.modified_ns, os.path.normcase(str(e.path)))
            )
        ]
    limit = ctx.limits.max_results
    hits = tuple(
        SearchHit(file=ctx.record(entry), matched_on=matched_on, snippets=snippets)
        for _, entry, matched_on, snippets in found[:limit]
    )
    return SearchResponse(
        hits=hits,
        truncated=len(found) > limit or scan.truncated or timed_out,
        skipped_counts={reason.value: count for reason, count in sorted(skipped.items())},
    )


def _modified_day(ctx: ToolContext, entry: FileEntry) -> date:
    return ctx.clock.local_time(entry.modified_ns / 1_000_000_000).date()
