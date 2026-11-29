"""``search_files`` and ``search_text``: find files in the approved folders.

Every file is found and read through the file policy. Terms are literal, case-insensitive
substrings, all terms must match and filters combine with AND. Dates are compared in local time,
inclusive at both ends. Results always say whether the search was cut short and how many files
were skipped, by reason.
"""

import os
from collections import Counter
from collections.abc import Iterable

from filedora.policy.access import FileEntry, FileSkipped, ScanResult, SkipReason
from filedora.tools.context import ToolContext, extension_of
from filedora.tools.schemas import TEXT_EXTENSIONS, SearchFilesArgs, SearchTextArgs
from filedora.tools.snippets import make_snippets
from filedora.types import MatchedOn, SearchHit, SearchResponse


def search_files(ctx: ToolContext, args: SearchFilesArgs) -> SearchResponse:
    """Files whose name contains every term and that pass the filters, newest first."""
    scan = _scan(ctx)
    terms = [term.lower() for term in args.name_terms or ()]
    found = [
        entry
        for entry in scan.entries
        if _passes_filters(ctx, entry, args.extensions, args)
        and all(term in entry.name.lower() for term in terms)
    ]
    found.sort(key=lambda entry: (-entry.modified_ns, _path_key(entry)))

    limit = _limit(ctx, args.limit)
    matched_on: tuple[MatchedOn, ...] = ("name",) if terms else ()
    hits = [SearchHit(file=ctx.record(entry), matched_on=matched_on) for entry in found[:limit]]
    return _response(hits, scan, scan.skipped, more_results=len(found) > limit)


def search_text(ctx: ToolContext, args: SearchTextArgs) -> SearchResponse:
    """Text files containing every term, with the most matches first."""
    scan = _scan(ctx)
    skipped = Counter(scan.skipped)
    terms = [term.lower() for term in args.terms]
    extensions = args.extensions or sorted(TEXT_EXTENSIONS)
    timed_out = False

    found: list[tuple[int, FileEntry, str]] = []
    for entry in scan.entries:
        if not _passes_filters(ctx, entry, extensions, args):
            continue
        if ctx.deadline is not None and ctx.monotonic() >= ctx.deadline:
            timed_out = True
            break
        if entry.size_bytes > ctx.limits.max_file_bytes:
            skipped[SkipReason.TOO_LARGE] += 1
            continue
        try:
            text = ctx.policy.read_text(entry, max_bytes=ctx.limits.max_file_bytes)
        except FileSkipped as e:
            skipped[e.reason] += 1
            continue
        lowered = text.lower()
        if all(term in lowered for term in terms):
            found.append((sum(lowered.count(term) for term in terms), entry, text))
    found.sort(key=lambda item: (-item[0], -item[1].modified_ns, _path_key(item[1])))

    limit = _limit(ctx, args.limit)
    hits = [
        SearchHit(
            file=ctx.record(entry),
            matched_on=("text",),
            snippets=tuple(
                make_snippets(
                    text,
                    args.terms,
                    max_snippets=ctx.limits.max_snippets,
                    max_chars=ctx.limits.max_snippet_chars,
                )
            ),
        )
        for _, entry, text in found[:limit]
    ]
    return _response(hits, scan, skipped, more_results=len(found) > limit or timed_out)


def _scan(ctx: ToolContext) -> ScanResult:
    return ctx.policy.scan(max_entries=ctx.limits.max_entries, deadline=ctx.deadline)


def _passes_filters(
    ctx: ToolContext,
    entry: FileEntry,
    extensions: Iterable[str] | None,
    args: SearchFilesArgs | SearchTextArgs,
) -> bool:
    if extensions is not None and extension_of(entry.path) not in extensions:
        return False
    if args.modified_from is None and args.modified_to is None:
        return True
    day = ctx.clock.local_time(entry.modified_ns / 1_000_000_000).date()
    if args.modified_from is not None and day < args.modified_from:
        return False
    return args.modified_to is None or day <= args.modified_to


def _limit(ctx: ToolContext, requested: int | None) -> int:
    return min(requested or ctx.limits.max_results, ctx.limits.max_results)


def _path_key(entry: FileEntry) -> tuple[str, str]:
    return os.path.normcase(str(entry.path)), str(entry.path)


def _response(
    hits: list[SearchHit],
    scan: ScanResult,
    skipped: Counter[SkipReason],
    *,
    more_results: bool,
) -> SearchResponse:
    return SearchResponse(
        hits=tuple(hits),
        truncated=more_results or scan.truncated or scan.timed_out,
        skipped_counts={reason.value: count for reason, count in sorted(skipped.items())},
    )
