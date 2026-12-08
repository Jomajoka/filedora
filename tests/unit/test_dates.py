"""Date phrases turned into date ranges by code: fixed "today", every phrase, typos, look-alikes."""

import random
from datetime import date, timedelta

import pytest

from filedora.tools.dates import DateRange, parse_dates

SUNDAY = date(2026, 11, 29)


def dates(question: str, today: date = SUNDAY) -> tuple[str | None, str | None] | None:
    found = parse_dates(question, today).dates
    if found is None:
        return None
    return (
        found.start.isoformat() if found.start else None,
        found.end.isoformat() if found.end else None,
    )


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        # Days
        ("today", ("2026-11-29", "2026-11-29")),
        ("yesterday", ("2026-11-28", "2026-11-28")),
        ("the day before yesterday", ("2026-11-27", "2026-11-27")),
        ("day before yesterday", ("2026-11-27", "2026-11-27")),
        # Calendar periods, weeks from Monday
        ("this week", ("2026-11-23", "2026-11-29")),
        ("last week", ("2026-11-16", "2026-11-22")),
        ("previous week", ("2026-11-16", "2026-11-22")),
        ("this month", ("2026-11-01", "2026-11-29")),
        ("last month", ("2026-10-01", "2026-10-31")),
        ("this year", ("2026-01-01", "2026-11-29")),
        ("last year", ("2025-01-01", "2025-12-31")),
        # Time up to today
        ("past week", ("2026-11-23", "2026-11-29")),
        ("past month", ("2026-10-30", "2026-11-29")),
        ("past year", ("2025-11-30", "2026-11-29")),
        ("last 3 days", ("2026-11-27", "2026-11-29")),
        ("past two weeks", ("2026-11-16", "2026-11-29")),
        ("last 6 months", ("2026-05-30", "2026-11-29")),
        # Ago
        ("3 days ago", ("2026-11-26", "2026-11-26")),
        ("a week ago", ("2026-11-16", "2026-11-22")),
        ("two weeks ago", ("2026-11-09", "2026-11-15")),
        ("a month ago", ("2026-10-01", "2026-10-31")),
        ("one year ago", ("2025-01-01", "2025-12-31")),
        # Weekdays (today is Sunday)
        ("last friday", ("2026-11-27", "2026-11-27")),
        ("last sunday", ("2026-11-22", "2026-11-22")),
        ("this monday", ("2026-11-23", "2026-11-23")),
        ("on monday", ("2026-11-23", "2026-11-23")),
        ("on sunday", ("2026-11-29", "2026-11-29")),
        ("on fri", ("2026-11-27", "2026-11-27")),
        # Months and days, the most recent one up to today without a year
        ("in march", ("2026-03-01", "2026-03-31")),
        ("in november", ("2026-11-01", "2026-11-30")),
        ("in december", ("2025-12-01", "2025-12-31")),
        ("in dec", ("2025-12-01", "2025-12-31")),
        ("in sept", ("2026-09-01", "2026-09-30")),
        ("march 2025", ("2025-03-01", "2025-03-31")),
        ("last march", ("2026-03-01", "2026-03-31")),
        ("last november", ("2025-11-01", "2025-11-30")),
        ("this december", ("2026-12-01", "2026-12-31")),
        ("5 march", ("2026-03-05", "2026-03-05")),
        ("march 5th 2025", ("2025-03-05", "2025-03-05")),
        ("on 30 november", ("2025-11-30", "2025-11-30")),
        ("feb 29 2028", ("2028-02-29", "2028-02-29")),
        ("budget in may", ("2026-05-01", "2026-05-31")),
        # Years
        ("in 2025", ("2025-01-01", "2025-12-31")),
        ("from 2024", ("2024-01-01", "2024-12-31")),
        ("during 2025", ("2025-01-01", "2025-12-31")),
        # Open ranges
        ("since june", ("2026-06-01", "2026-11-29")),
        ("since last week", ("2026-11-16", "2026-11-29")),
        ("after last week", ("2026-11-23", None)),
        ("before 2025", (None, "2024-12-31")),
        ("before march 2026", (None, "2026-02-28")),
        # Several phrases: one range covering them all
        ("last year and this year", ("2025-01-01", "2026-11-29")),
        ("in march or in april", ("2026-03-01", "2026-04-30")),
        ("before 2020 or last week", (None, "2026-11-22")),
        # Case is ignored
        ("LAST Month", ("2026-10-01", "2026-10-31")),
    ],
)
def test_phrases(question: str, expected: tuple[str | None, str | None]) -> None:
    assert dates(question) == expected


@pytest.mark.parametrize(
    "question",
    [
        "",
        "where is my dal recipe",
        "may I find my notes",
        "march budget",
        "notes from jane",
        "in match notes",
        "taxes 2025",
        "sun hat",
        "monday standup notes",
        "a weak signal",
        "sundry items",
        "lst weak notes",
        "for weeks",
        "february 30 2025",
        "in",
        "the and of",
        "since",
        "last",
        "3 days",
        "in 1066",
        "past bear sightings",  # One letter from "year", but the first letter differs.
        "the last wake",  # Two letters from "week": too many for a short word.
        "past dear friends",
    ],
)
def test_not_dates(question: str) -> None:
    assert dates(question) is None


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("yesterdy", ("2026-11-28", "2026-11-28")),
        ("yestrday", ("2026-11-28", "2026-11-28")),
        ("last weak", ("2026-11-16", "2026-11-22")),
        ("lst week", ("2026-11-16", "2026-11-22")),
        ("last mnth", ("2026-10-01", "2026-10-31")),
        ("last yeer", ("2025-01-01", "2025-12-31")),
        ("on wensday", ("2026-11-25", "2026-11-25")),
        ("on firday", ("2026-11-27", "2026-11-27")),
        ("in febuary", ("2026-02-01", "2026-02-28")),
        ("in agust", ("2026-08-01", "2026-08-31")),
    ],
)
def test_misspelled_date_words(question: str, expected: tuple[str, str]) -> None:
    assert dates(question) == expected


def test_year_and_leap_year_boundaries() -> None:
    new_year = date(2027, 1, 1)
    assert dates("last month", new_year) == ("2026-12-01", "2026-12-31")
    assert dates("in december", new_year) == ("2026-12-01", "2026-12-31")
    assert dates("last week", new_year) == ("2026-12-21", "2026-12-27")
    leap_day = date(2028, 2, 29)
    assert dates("a year ago", leap_day) == ("2027-01-01", "2027-12-31")
    assert dates("past year", leap_day) == ("2027-03-01", "2028-02-29")
    end_of_march = date(2026, 3, 31)
    assert dates("last month", end_of_march) == ("2026-02-01", "2026-02-28")
    assert dates("past month", end_of_march) == ("2026-03-01", "2026-03-31")


def test_date_words_leave_the_text_but_months_and_years_stay() -> None:
    assert parse_dates("my budget from last month", SUNDAY).text == "my budget"
    assert parse_dates("what did I save yesterday?", SUNDAY).text == "what did I save ?"
    assert parse_dates("receipts from march 5th 2025", SUNDAY).text == "receipts march 2025"
    assert parse_dates("receipts in febuary", SUNDAY).text == "receipts february"
    assert parse_dates("where is my dal recipe", SUNDAY).text == "where is my dal recipe"


def test_phrases_are_reported_as_written() -> None:
    query = parse_dates("Notes from LST week and Yesterdy", SUNDAY)
    assert query.phrases == ("from LST week", "Yesterdy")


def test_date_range_membership() -> None:
    november = DateRange(date(2026, 11, 1), date(2026, 11, 30))
    assert date(2026, 11, 1) in november
    assert date(2026, 11, 30) in november
    assert date(2026, 12, 1) not in november
    assert date(2026, 1, 1) in DateRange(None, date(2026, 1, 1))
    assert "2026-11-05" not in november


def test_random_questions_never_crash_and_give_ordered_ranges() -> None:
    pieces = [
        "in", "on", "since", "before", "after", "last", "this", "past", "the", "day", "ago",
        "week", "weeks", "month", "year", "a", "3", "31", "5th", "2025", "1999", "may",
        "march", "feb", "friday", "sun", "yesterday", "yesterdy", "today", "notes", "of",
        "budget", ",", "?", "and", "999", "0", "29", "february", "lst", "weak", "  ",
    ]  # fmt: skip
    generator = random.Random(20261208)  # noqa: S311 - repeatable test input, not secrets
    for _ in range(5000):
        question = " ".join(generator.choices(pieces, k=generator.randint(0, 8)))
        today = date(2026, 1, 1) + timedelta(days=generator.randint(0, 800))
        query = parse_dates(question, today)
        assert parse_dates(question, today) == query
        if query.dates is not None:
            assert query.phrases
            start, end = query.dates.start, query.dates.end
            if start is not None and end is not None:
                assert start <= end, question
        else:
            assert query.phrases == ()
