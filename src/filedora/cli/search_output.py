"""How ``filedora search`` shows its results, as text or JSON.

The JSON shape is a public interface. Adding a field keeps the ``schema_version``; removing
or renaming a field, or changing its type or meaning, needs a new one. JSON is
written with ``ensure_ascii=True``, so control characters in names and snippets are escaped
(``\\u001b``) and programs still get the exact text. Text output passes everything from the
filesystem through :func:`sanitize`.

A search is **incomplete** when it may have missed files the user can see: results over the
limit, the scan or time limit, files that could not be read, or approved folders that could not
be searched. Files skipped on purpose by the safety rules (hidden, denied, links) don't make a
search incomplete. They are listed on a separate line.
"""

import json
from collections.abc import Mapping, Sequence
from typing import Any

from filedora.cli.sanitize import sanitize
from filedora.engine.service import SearchResult
from filedora.policy.access import SAFETY_SKIPS
from filedora.tools.dates import DateQuery, DateRange
from filedora.types import SearchHit

JSON_SCHEMA_VERSION = 1


def is_incomplete(result: SearchResult) -> bool:
    missed, _ = split_skips(result.response.skipped_counts)
    return bool(result.response.truncated or result.unavailable or missed)


def to_json(result: SearchResult) -> str:
    response = result.response
    data: dict[str, Any] = {
        "schema_version": JSON_SCHEMA_VERSION,
        "words": list(result.words),
        "dates": _dates_json(result.dates),
        "hits": [hit_json(hit) for hit in response.hits],
        "incomplete": is_incomplete(result),
        "truncated": response.truncated,
        "skipped_counts": dict(response.skipped_counts),
        "unavailable_folders": [
            {"folder": folder.folder, "reason": folder.reason} for folder in result.unavailable
        ],
    }
    return json.dumps(data, ensure_ascii=True, indent=2)


def to_text(result: SearchResult) -> list[str]:
    response = result.response
    words = ", ".join(sanitize(word) for word in result.words)
    dates = result.dates.dates
    lines: list[str] = []
    count = len(response.hits)
    # With dates, files that have none of the words may be listed by date alone.
    by_date_only = count > 0 and all(not hit.matched_on for hit in response.hits)
    if words and count and not by_date_only:
        lines.append(f"{_files(count)} matched: {words}")
    elif words:
        lines.append(f"No files matched: {words}")
    if by_date_only:
        lines.append(f"{_files(count)} modified in the dates")
    elif not words:
        lines.append("No files modified in the dates")
    if dates is not None:
        phrases = ", ".join(sanitize(phrase) for phrase in result.dates.phrases)
        lines.append(f"Dates: {describe_dates(dates)} ({phrases})")
    for hit in response.hits:
        outside = dates is not None and hit.file.modified_at.date() not in dates
        lines.extend(hit_lines(hit, outside_dates=outside))
    unavailable = [
        f"folder not searched: {sanitize(folder.folder)} ({folder.reason})"
        for folder in result.unavailable
    ]
    lines.extend(
        notices(
            truncated=response.truncated,
            skipped_counts=response.skipped_counts,
            unavailable=unavailable,
        )
    )
    return lines


def hit_lines(hit: SearchHit, *, outside_dates: bool = False) -> list[str]:
    """One hit as text, after a blank line. Shared with ``filedora ask``."""
    details = "modified " + hit.file.modified_at.strftime("%Y-%m-%d %H:%M")
    if outside_dates:
        details += " (outside the dates)"
    if hit.matched_on:
        details += f", matched in {' and '.join(hit.matched_on)}"
    lines = ["", sanitize(hit.file.path), f"  {details}"]
    lines.extend(f"  {s.line_number}: {sanitize(s.text)}" for s in hit.snippets)
    return lines


def hit_json(hit: SearchHit) -> dict[str, Any]:
    """One hit as JSON. Shared with ``filedora ask``."""
    # Per-run file IDs mean nothing outside the run, so they are left out.
    return {
        "path": hit.file.path,
        "name": hit.file.name,
        "extension": hit.file.extension,
        "size_bytes": hit.file.size_bytes,
        "modified_at": hit.file.modified_at.isoformat(),
        "matched_on": list(hit.matched_on),
        "snippets": [{"line_number": s.line_number, "text": s.text} for s in hit.snippets],
    }


def describe_dates(dates: DateRange) -> str:
    """Such as "2026-10-01 to 2026-10-31", "from 2026-06-01" or "up to 2024-12-31"."""
    if dates.start is not None and dates.end is not None:
        if dates.start == dates.end:
            return dates.start.isoformat()
        return f"{dates.start.isoformat()} to {dates.end.isoformat()}"
    if dates.start is not None:
        return f"from {dates.start.isoformat()}"
    if dates.end is not None:
        return f"up to {dates.end.isoformat()}"
    return "any date"


def _dates_json(query: DateQuery) -> dict[str, Any] | None:
    if query.dates is None:
        return None
    start, end = query.dates.start, query.dates.end
    return {
        "from": start.isoformat() if start is not None else None,
        "to": end.isoformat() if end is not None else None,
        "phrases": list(query.phrases),
    }


def split_skips(skipped_counts: Mapping[str, int]) -> tuple[dict[str, int], dict[str, int]]:
    """Split the skip counts into ``(missed, safety)``, keeping their order.

    ``missed`` are files the user could not see in the results (so the search is incomplete);
    ``safety`` are files skipped on purpose by the safety rules.
    """
    missed: dict[str, int] = {}
    safety: dict[str, int] = {}
    for reason, count in skipped_counts.items():
        (safety if reason in SAFETY_SKIPS else missed)[reason] = count
    return missed, safety


def notices(
    *, truncated: bool, skipped_counts: Mapping[str, int], unavailable: Sequence[str]
) -> list[str]:
    """The "Search incomplete" and "Skipped by safety rules" lines. Shared with ``filedora ask``.

    ``unavailable`` describes the folders that could not be searched, already sanitized.
    """
    lines: list[str] = []
    missed, safety = split_skips(skipped_counts)
    reasons: list[str] = []
    if truncated:
        reasons.append("results or files examined reached a limit")
    if missed:
        reasons.append(f"{_files(sum(missed.values()))} could not be read ({_list(missed)})")
    reasons.extend(unavailable)
    if reasons:
        lines.append("Search incomplete: " + "; ".join(reasons) + ".")
    if safety:
        lines.append(f"Skipped by safety rules: {_files(sum(safety.values()))} ({_list(safety)}).")
    return ["", *lines] if lines else []


def _files(count: int) -> str:
    return f"{count} file{'s' if count != 1 else ''}"


def _list(counts: dict[str, int]) -> str:
    return ", ".join(f"{reason.replace('_', ' ')} {count}" for reason, count in counts.items())
