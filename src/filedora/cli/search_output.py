"""How ``filedora search`` shows its results, as text or JSON.

The JSON shape is a public interface: change it only with a new ``schema_version``. JSON is
written with ``ensure_ascii=True``, so control characters in names and snippets are escaped
(``\\u001b``) and programs still get the exact text. Text output passes everything from the
filesystem through :func:`sanitize`.

A search is **incomplete** when it may have missed files the user can see: results over the
limit, the scan or time limit, files that could not be read, or approved folders that could not
be searched. Files skipped on purpose by the safety rules (hidden, denied, links) don't make a
search incomplete. They are listed on a separate line.
"""

import json
from typing import Any

from filedora.cli.sanitize import sanitize
from filedora.engine.service import SearchResult
from filedora.policy.access import SAFETY_SKIPS
from filedora.types import SearchHit

JSON_SCHEMA_VERSION = 1


def is_incomplete(result: SearchResult) -> bool:
    return bool(result.response.truncated or result.unavailable or _split_skips(result)[0])


def to_json(result: SearchResult) -> str:
    response = result.response
    data: dict[str, Any] = {
        "schema_version": JSON_SCHEMA_VERSION,
        "words": list(result.words),
        "hits": [_hit_json(hit) for hit in response.hits],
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
    lines: list[str] = []
    if response.hits:
        count = len(response.hits)
        lines.append(f"{count} file{'s' if count != 1 else ''} matched: {words}")
    else:
        lines.append(f"No files matched: {words}")
    for hit in response.hits:
        lines.append("")
        lines.append(sanitize(hit.file.path))
        modified = hit.file.modified_at.strftime("%Y-%m-%d %H:%M")
        lines.append(f"  modified {modified}, matched in {' and '.join(hit.matched_on)}")
        for snippet in hit.snippets:
            lines.append(f"  {snippet.line_number}: {sanitize(snippet.text)}")
    lines.extend(_notices(result))
    return lines


def _hit_json(hit: SearchHit) -> dict[str, Any]:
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


def _split_skips(result: SearchResult) -> tuple[dict[str, int], dict[str, int]]:
    """Split the skip counts into ``(missed, safety)``, keeping their order.

    ``missed`` are files the user could not see in the results (so the search is incomplete);
    ``safety`` are files skipped on purpose by the safety rules.
    """
    missed: dict[str, int] = {}
    safety: dict[str, int] = {}
    for reason, count in result.response.skipped_counts.items():
        (safety if reason in SAFETY_SKIPS else missed)[reason] = count
    return missed, safety


def _notices(result: SearchResult) -> list[str]:
    notices: list[str] = []
    missed, safety = _split_skips(result)
    if is_incomplete(result):
        reasons: list[str] = []
        if result.response.truncated:
            reasons.append("results or files examined reached a limit")
        if missed:
            reasons.append(f"{_files(sum(missed.values()))} could not be read ({_list(missed)})")
        for folder in result.unavailable:
            reasons.append(f"folder not searched: {sanitize(folder.folder)} ({folder.reason})")
        notices.append("Search incomplete: " + "; ".join(reasons) + ".")
    if safety:
        notices.append(
            f"Skipped by safety rules: {_files(sum(safety.values()))} ({_list(safety)})."
        )
    return ["", *notices] if notices else []


def _files(count: int) -> str:
    return f"{count} file{'s' if count != 1 else ''}"


def _list(counts: dict[str, int]) -> str:
    return ", ".join(f"{reason.replace('_', ' ')} {count}" for reason, count in counts.items())
