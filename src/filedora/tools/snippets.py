"""Build short, deterministic previews of text-search matches."""

import bisect
import itertools
from collections.abc import Callable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Snippet:
    """A matching line and its 1-based position in the source text."""

    line_number: int
    text: str


def _original_span(line: str, start: int, end: int) -> tuple[int, int]:
    """Map a span in ``line.lower()`` back to the same characters in ``line``.

    Some characters get longer when lowercased (``"İ".lower()`` is two characters), so
    positions in the lowercased line can be past the matching text in the original line.
    """
    # starts[i] is where line[i] begins in the lowercased line.
    starts = list(itertools.accumulate((len(c.lower()) for c in line), initial=0))
    return bisect.bisect_right(starts, start) - 1, bisect.bisect_left(starts, end)


def _shorten_line(line: str, match_start: int, match_end: int, max_chars: int) -> str:
    """Return a bounded window around a match, marking truncated ends."""
    if len(line) <= max_chars:
        return line
    if max_chars <= 0:
        return ""
    if max_chars == 1:
        return "…"
    if max_chars == 2:
        return "……"

    # Reserve room for both truncation markers. The match is kept in the window
    # whenever it is shorter than the available content area.
    content_size = max_chars - 2
    context_size = max(0, content_size - (match_end - match_start))
    start = max(0, match_start - context_size // 2)
    end = start + content_size

    if end > len(line):
        end = len(line)
        start = max(0, end - content_size)

    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(line) else ""
    return f"{prefix}{line[start:end]}{suffix}"


def make_snippets(
    text: str,
    terms: Sequence[str],
    *,
    max_snippets: int = 3,
    max_chars: int = 200,
    find: Callable[[str], tuple[int, int] | None] | None = None,
) -> list[Snippet]:
    """Return the first matching lines as short, 1-based snippets.

    Matching uses literal, case-insensitive substrings of ``terms``, unless ``find`` is given:
    then ``find(line)`` returns where the match is in the line (or ``None``) and ``terms`` only
    needs to be non-empty. Only LF separates lines; CRLF and CR are normalized first so line
    numbers remain predictable.
    """
    non_empty_terms = [term.lower() for term in terms if term]
    if not non_empty_terms or max_snippets <= 0 or not text:
        return []

    normalized_text = text.replace("\r\n", "\n").replace("\r", "\n")
    snippets: list[Snippet] = []

    for line_number, raw_line in enumerate(normalized_text.split("\n"), start=1):
        line = raw_line.strip()
        if find is not None:
            span = find(line)
            if span is not None:
                snippets.append(
                    Snippet(line_number=line_number, text=_shorten_line(line, *span, max_chars))
                )
                if len(snippets) >= max_snippets:
                    break
            continue
        lowered_line = line.lower()

        match_positions = [
            (position, position + len(term))
            for term in non_empty_terms
            if (position := lowered_line.find(term)) >= 0
        ]
        if not match_positions:
            continue

        match_start, match_end = _original_span(line, *min(match_positions))
        snippet_text = _shorten_line(line, match_start, match_end, max_chars)
        snippets.append(Snippet(line_number=line_number, text=snippet_text))

        if len(snippets) >= max_snippets:
            break

    return snippets
