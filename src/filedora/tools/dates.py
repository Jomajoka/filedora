"""Date phrases in a question, turned into an exact date range by code, not by the model.

``parse_dates("my budget from last month", today)`` finds "last month" and returns the dates it
means, worked out from ``today``, plus the question without the date words. The same question
gives the same dates every time, with or without a model. Pure code: no files, no network.

What is understood (case is ignored):

- ``today``, ``yesterday``, ``the day before yesterday``
- ``this`` or ``last`` ``week``/``month``/``year``: calendar periods, weeks from Monday, up to
  today for "this". ``past week``/``month``/``year`` and ``last 3 days``, ``past two weeks``:
  that much time up to today.
- ``3 days ago``, ``two weeks ago``, ``a month ago``: that day, or the week, month or year it
  falls in.
- ``last friday`` (the most recent one before today), ``this monday``, ``on monday``.
- Months and days: ``in march``, ``march 2025``, ``last march``, ``5 march``, ``march 5th 2025``,
  abbreviations such as ``mar`` and ``sept``. Without a year, the most recent one up to today.
- Years: ``in 2025``, ``from 2025``, ``during 2025``.
- ``since``, ``after`` and ``before`` any of these: ``since june``, ``before 2025``.

A month, weekday or year on its own is not a date, because "may", "march" and "sun" are also
ordinary words and "taxes 2025" is more likely a name: it needs ``in``, ``on``, ``last``,
``this``, a day number or a year next to it. Spelling mistakes in date words are corrected
("yesterdy", "febuary", "wensday", "last weak") from a fixed list of date words only, and only
in a phrase with at least one correctly spelled word ("on wensday"), or for "yesterday" alone.
Months close to everyday words or names (may, march, june, july) are never corrected.

The date words are removed from the question's text, except month names and years, which stay
as search words because they often appear in file names ("march-budget.md", "taxes-2025.pdf").
Several phrases give one range covering them all.
"""

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

_MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}
_MONTH_ABBREVIATIONS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "sept": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_WEEKDAYS = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}
_WEEKDAY_ABBREVIATIONS = {
    "mon": 0,
    "tue": 1,
    "tues": 1,
    "wed": 2,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "fri": 4,
    "sat": 5,
    "sun": 6,
}
_UNITS = {
    "day": "day",
    "days": "day",
    "week": "week",
    "weeks": "week",
    "month": "month",
    "months": "month",
    "year": "year",
    "years": "year",
}
_NUMBERS = {
    "a": 1,
    "an": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
}
_MODIFIERS = {"this": "this", "last": "last", "previous": "last", "past": "past"}
_CONTEXT = frozenset({"in", "on", "during", "from", "of"})
_OPEN = frozenset({"since", "after", "before"})
_OTHER = frozenset({"today", "yesterday", "ago", "the"})

_EXACT = frozenset(
    {
        *_MONTHS,
        *_MONTH_ABBREVIATIONS,
        *_WEEKDAYS,
        *_WEEKDAY_ABBREVIATIONS,
        *_UNITS,
        *_NUMBERS,
        *_MODIFIERS,
        *_CONTEXT,
        *_OPEN,
        *_OTHER,
    }
)
_FUZZY_TARGETS = tuple(
    sorted(
        {*_MONTHS, *_WEEKDAYS, *_UNITS, "this", "last", "past", "today", "yesterday"}
        - {"may", "march", "june", "july", "day"}
    )
)
"""Words a misspelling may be corrected to. Left out: words one letter from common words or
names ("match", "jane", "julie"), and words too short to correct safely."""
_NOT_CORRECTED = frozenset({"for", "from", "that", "than", "then", "they", "them", "these"})
_DAY = re.compile(r"(\d{1,2})(?:st|nd|rd|th)?")
_YEAR = re.compile(r"(19[7-9]\d|20\d\d|2100)")
_MAX_PHRASES = 20


@dataclass(frozen=True)
class DateRange:
    """Inclusive. ``None`` means open on that side."""

    start: date | None
    end: date | None

    def __contains__(self, day: object) -> bool:
        if not isinstance(day, date):
            return False
        return (self.start is None or day >= self.start) and (self.end is None or day <= self.end)


@dataclass(frozen=True)
class DateQuery:
    dates: DateRange | None
    """``None`` when the question has no date phrase."""
    phrases: tuple[str, ...]
    """The date phrases as written in the question, for showing what was understood."""
    text: str
    """The question without its date words; months and years stay, with spelling corrected."""


@dataclass(frozen=True)
class _Token:
    text: str
    start: int
    end: int
    word: str
    """The date word this token is, if any, after spelling correction; else the token."""
    exact: bool
    """Spelled exactly as a date word (or not a date word at all)."""


@dataclass(frozen=True)
class _Match:
    length: int
    dates: DateRange


def parse_dates(question: str, today: date) -> DateQuery:
    """Find the date phrases in ``question`` and the dates they mean, counted from ``today``."""
    text = unicodedata.normalize("NFC", question)
    tokens = [_token(m.group(), m.start(), m.end()) for m in re.finditer(r"[^\W_]+", text)]
    found: list[tuple[int, _Match]] = []
    i = 0
    while i < len(tokens) and len(found) < _MAX_PHRASES:
        match = _match_at(tokens, i, today)
        if match is None:
            i += 1
            continue
        found.append((i, match))
        i += match.length
    if not found:
        return DateQuery(dates=None, phrases=(), text=text)

    phrases = []
    pieces = []
    position = 0
    for first, match in found:
        used = tokens[first : first + match.length]
        phrases.append(text[used[0].start : used[-1].end])
        for token in used:
            pieces.append(text[position : token.start])
            position = token.end
            if token.word in _MONTHS or _YEAR.fullmatch(token.word):
                pieces.append(token.word)  # Kept as a search word, spelled correctly.
    pieces.append(text[position:])
    return DateQuery(
        dates=_cover([match.dates for _, match in found]),
        phrases=tuple(phrases),
        text=" ".join("".join(pieces).split()),
    )


def _token(text: str, start: int, end: int) -> _Token:
    lowered = text.lower()
    if lowered in _EXACT or any(ch.isdigit() for ch in lowered):
        return _Token(text, start, end, lowered, exact=True)
    if len(lowered) >= 3 and lowered not in _NOT_CORRECTED:
        corrected = _correct(lowered)
        if corrected is not None:
            return _Token(text, start, end, corrected, exact=False)
    return _Token(text, start, end, lowered, exact=True)


def _correct(word: str) -> str | None:
    """The date word ``word`` is a misspelling of, or ``None``.

    Same first letter, and at most 1 edit (2 for words of 7 letters or more), counting a swap of
    two neighbouring letters as one. When two date words are equally close, none is chosen.
    """
    best: list[str] = []
    best_distance = 3
    for target in _FUZZY_TARGETS:
        if target[0] != word[0] or abs(len(target) - len(word)) > 2:
            continue
        allowed = 2 if len(target) >= 7 else 1
        distance = _edits(word, target)
        if distance <= allowed and distance < best_distance:
            best, best_distance = [target], distance
        elif distance <= allowed and distance == best_distance:
            best.append(target)
    return best[0] if len(best) == 1 else None


def _edits(a: str, b: str) -> int:
    """Edits to turn ``a`` into ``b``: insert, delete, replace, or swap neighbours."""
    previous2: list[int] = []
    previous = list(range(len(b) + 1))
    for i, char_a in enumerate(a, 1):
        current = [i] + [0] * len(b)
        for j, char_b in enumerate(b, 1):
            current[j] = min(
                previous[j] + 1,
                current[j - 1] + 1,
                previous[j - 1] + (char_a != char_b),
            )
            if i > 1 and j > 1 and char_a == b[j - 2] and a[i - 2] == char_b:
                current[j] = min(current[j], previous2[j - 2] + 1)
        previous2, previous = previous, current
    return previous[len(b)]


def _match_at(tokens: list[_Token], i: int, today: date) -> _Match | None:
    """The longest date phrase starting at token ``i``, if any."""
    words = [token.word for token in tokens[i:]]
    first = words[0]
    match: _Match | None = None
    if first in _OPEN:
        inner = _phrase(words[1:], today, context=True)
        if inner is not None:
            match = _Match(inner.length + 1, _open_range(first, inner.dates, today))
    elif first in _CONTEXT:
        inner = _phrase(words[1:], today, context=True)
        if inner is not None:
            match = _Match(inner.length + 1, inner.dates)
    else:
        match = _phrase(words, today, context=False)
    if match is None:
        return None
    used = tokens[i : i + match.length]
    if any(token.exact and token.word in _EXACT for token in used):
        return match
    if len(used) == 1 and used[0].word == "yesterday":
        return match  # "yesterdy" alone: long enough to be sure.
    return None


def _phrase(words: list[str], today: date, *, context: bool) -> _Match | None:
    if not words:
        return None  # "in" or "since" at the end of the question.
    for pattern in _PATTERNS:
        match = pattern(words, today, context)
        if match is not None:
            return match
    return None


def _relative_day(words: list[str], today: date, _context: bool) -> _Match | None:
    for phrase, days in (
        (["the", "day", "before", "yesterday"], 2),
        (["day", "before", "yesterday"], 2),
        (["yesterday"], 1),
        (["today"], 0),
    ):
        if words[: len(phrase)] == phrase:
            day = today - timedelta(days=days)
            return _Match(len(phrase), DateRange(day, day))
    return None


def _modifier_unit(words: list[str], today: date, _context: bool) -> _Match | None:
    if len(words) < 2 or words[0] not in _MODIFIERS:
        return None
    modifier = _MODIFIERS[words[0]]
    number = _number(words[1])
    if number is not None and len(words) >= 3 and words[2] in _UNITS and modifier != "this":
        return _Match(3, DateRange(_back(today, _UNITS[words[2]], number) + _ONE_DAY, today))
    unit = _UNITS.get(words[1])
    if unit is None or unit == "day":
        return None
    if modifier == "past":
        return _Match(2, DateRange(_back(today, unit, 1) + _ONE_DAY, today))
    period = _period(today, unit, 0 if modifier == "this" else 1)
    end = today if modifier == "this" else period.end
    return _Match(2, DateRange(period.start, end))


def _ago(words: list[str], today: date, _context: bool) -> _Match | None:
    if len(words) < 3 or words[2] != "ago" or words[1] not in _UNITS:
        return None
    number = _number(words[0])
    if number is None:
        return None
    unit = _UNITS[words[1]]
    then = _back(today, unit, number)
    if unit == "day":
        return _Match(3, DateRange(then, then))
    return _Match(3, _period(then, unit, 0, full=True))


def _weekday(words: list[str], today: date, context: bool) -> _Match | None:
    if words[0] in _MODIFIERS and len(words) >= 2 and _weekday_number(words[1]) is not None:
        target = _weekday_number(words[1])
        assert target is not None  # noqa: S101 - checked above
        if words[0] == "this":
            day = today - timedelta(days=today.weekday()) + timedelta(days=target)
        else:
            day = today - timedelta(days=(today.weekday() - target - 1) % 7 + 1)
        return _Match(2, DateRange(day, day))
    target = _weekday_number(words[0])
    if target is None or not context:
        return None
    day = today - timedelta(days=(today.weekday() - target) % 7)
    return _Match(1, DateRange(day, day))


def _month_and_day(words: list[str], today: date, context: bool) -> _Match | None:
    """``march``, ``march 2025``, ``5 march``, ``march 5th 2025``, ``last march``."""
    position = 0
    modifier = None
    if words[0] in ("this", "last"):
        modifier = words[0]
        position = 1
    day = _day(words[position]) if position < len(words) else None
    if day is not None:
        position += 1
    month = _month(words[position]) if position < len(words) else None
    if month is None:
        return None
    position += 1
    if day is None and position < len(words) and _day(words[position]) is not None:
        day = _day(words[position])
        position += 1
    year = None
    if position < len(words) and _YEAR.fullmatch(words[position]):
        year = int(words[position])
        position += 1
    if not (context or modifier or day is not None or year is not None):
        return None
    if year is None:
        if modifier == "this":
            year = today.year
        elif modifier == "last":
            year = today.year if month < today.month else today.year - 1
        else:
            year = today.year if (month, day or 1) <= (today.month, today.day) else today.year - 1
    try:
        if day is not None:
            exact = date(year, month, day)
            return _Match(position, DateRange(exact, exact))
        start = date(year, month, 1)
    except ValueError:
        return None  # Such as February 30.
    return _Match(position, DateRange(start, _month_end(start)))


def _year(words: list[str], _today: date, context: bool) -> _Match | None:
    if not context or not _YEAR.fullmatch(words[0]):
        return None
    year = int(words[0])
    return _Match(1, DateRange(date(year, 1, 1), date(year, 12, 31)))


_PATTERNS: tuple[Callable[[list[str], date, bool], _Match | None], ...] = (
    _relative_day,
    _ago,
    _weekday,
    _month_and_day,
    _modifier_unit,
    _year,
)
_ONE_DAY = timedelta(days=1)


def _number(word: str) -> int | None:
    if word in _NUMBERS:
        return _NUMBERS[word]
    if word.isdigit() and 1 <= int(word) <= 999:
        return int(word)
    return None


def _day(word: str) -> int | None:
    match = _DAY.fullmatch(word)
    if match is None:
        return None
    day = int(match.group(1))
    return day if 1 <= day <= 31 else None


def _month(word: str) -> int | None:
    return _MONTHS.get(word) or _MONTH_ABBREVIATIONS.get(word)


def _weekday_number(word: str) -> int | None:
    if word in _WEEKDAYS:
        return _WEEKDAYS[word]
    return _WEEKDAY_ABBREVIATIONS.get(word)


def _back(today: date, unit: str, count: int) -> date:
    """``count`` units before ``today``. Months and years keep the day where they can."""
    if unit == "day":
        return today - timedelta(days=count)
    if unit == "week":
        return today - timedelta(weeks=count)
    months = count if unit == "month" else 12 * count
    total = today.year * 12 + today.month - 1 - months
    year, month = divmod(total, 12)
    first = date(max(year, 1), month + 1, 1)
    return first.replace(day=min(today.day, _month_end(first).day))


def _period(day: date, unit: str, back: int, *, full: bool = True) -> DateRange:
    """The calendar week, month or year containing ``day``, ``back`` periods earlier."""
    if unit == "week":
        start = day - timedelta(days=day.weekday()) - timedelta(weeks=back)
        return DateRange(start, start + timedelta(days=6))
    if unit == "month":
        first = _back(day.replace(day=1), "month", back)
        return DateRange(first, _month_end(first))
    year = day.year - back
    return DateRange(date(year, 1, 1), date(year, 12, 31))


def _month_end(first: date) -> date:
    following = date(first.year + first.month // 12, first.month % 12 + 1, 1)
    return following - _ONE_DAY


def _open_range(word: str, dates: DateRange, today: date) -> DateRange:
    if word == "since":
        return DateRange(dates.start, today)
    if word == "after":
        return DateRange(dates.end + _ONE_DAY if dates.end else None, None)
    return DateRange(None, dates.start - _ONE_DAY if dates.start else None)


def _cover(ranges: list[DateRange]) -> DateRange:
    """One range covering all of ``ranges``."""
    starts = [r.start for r in ranges]
    ends = [r.end for r in ranges]
    start = None if None in starts else min(s for s in starts if s is not None)
    end = None if None in ends else max(e for e in ends if e is not None)
    return DateRange(start, end)
