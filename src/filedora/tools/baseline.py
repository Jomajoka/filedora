"""The keyword-search baseline behind ``filedora search``, with no model.

The query is split into words with :func:`query_words` (stop words dropped). A file matches a
word when the word appears, case-insensitively, in its name or (for ``.txt`` and ``.md`` files)
in its text. Files are ranked by how many distinct words they match, then newest first, then
path. Dates in the query are not interpreted: that is the agent's job, and the evaluation
measures the difference.
"""

import os
from collections import Counter

from filedora.policy.access import FileEntry, FileSkipped, SkipReason
from filedora.tools.context import ToolContext, extension_of
from filedora.tools.schemas import TEXT_EXTENSIONS
from filedora.tools.snippets import Snippet, make_snippets
from filedora.types import MatchedOn, SearchHit, SearchResponse


def keyword_search(ctx: ToolContext, words: list[str]) -> SearchResponse:
    """Rank the approved files by how many distinct ``words`` they contain."""
    scan = ctx.policy.scan(max_entries=ctx.limits.max_entries, deadline=ctx.deadline)
    skipped = Counter(scan.skipped)
    timed_out = scan.timed_out
    lowered_words = [word.lower() for word in words]

    found: list[tuple[int, FileEntry, tuple[MatchedOn, ...], tuple[Snippet, ...]]] = []
    for entry in scan.entries:
        if ctx.deadline is not None and ctx.monotonic() >= ctx.deadline:
            timed_out = True
            break
        name = entry.name.lower()
        in_name = {word for word in lowered_words if word in name}
        in_text: set[str] = set()
        text = ""
        if extension_of(entry.path) in TEXT_EXTENSIONS:
            if entry.size_bytes > ctx.limits.max_file_bytes:
                skipped[SkipReason.TOO_LARGE] += 1
            else:
                try:
                    text = ctx.policy.read_text(entry, max_bytes=ctx.limits.max_file_bytes)
                except FileSkipped as e:
                    skipped[e.reason] += 1
                lowered = text.lower()
                in_text = {word for word in lowered_words if word in lowered}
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
            [word for word in words if word.lower() in in_text],
            max_snippets=ctx.limits.max_snippets,
            max_chars=ctx.limits.max_snippet_chars,
        )
        found.append((len(matched), entry, matched_on, tuple(snippets)))

    found.sort(
        key=lambda item: (-item[0], -item[1].modified_ns, os.path.normcase(str(item[1].path)))
    )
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
