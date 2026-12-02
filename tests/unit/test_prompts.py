"""The system prompt: today's date, the timezone and exact meanings for date phrases."""

from datetime import date, datetime, timedelta, timezone

from filedora.engine.prompts import date_phrases, system_prompt

IST = timezone(timedelta(hours=5, minutes=30))


def test_date_phrases_on_a_sunday_in_november() -> None:
    phrases = date_phrases(date(2026, 11, 29))
    assert phrases == {
        "today": (date(2026, 11, 29), date(2026, 11, 29)),
        "yesterday": (date(2026, 11, 28), date(2026, 11, 28)),
        "this week": (date(2026, 11, 23), date(2026, 11, 29)),
        "last week": (date(2026, 11, 16), date(2026, 11, 22)),
        "this month": (date(2026, 11, 1), date(2026, 11, 29)),
        "last month": (date(2026, 10, 1), date(2026, 10, 31)),
        "this year": (date(2026, 1, 1), date(2026, 11, 29)),
        "last year": (date(2025, 1, 1), date(2025, 12, 31)),
    }


def test_last_month_in_january_is_the_previous_december() -> None:
    assert date_phrases(date(2027, 1, 10))["last month"] == (date(2026, 12, 1), date(2026, 12, 31))


def test_last_month_after_a_leap_february() -> None:
    assert date_phrases(date(2028, 3, 31))["last month"] == (date(2028, 2, 1), date(2028, 2, 29))


def test_on_the_first_of_the_month() -> None:
    phrases = date_phrases(date(2026, 12, 1))
    assert phrases["this month"] == (date(2026, 12, 1), date(2026, 12, 1))
    assert phrases["yesterday"] == (date(2026, 11, 30), date(2026, 11, 30))


def test_week_starts_on_monday() -> None:
    monday = date(2026, 11, 23)
    assert date_phrases(monday)["this week"] == (monday, monday)
    assert date_phrases(monday)["last week"] == (date(2026, 11, 16), date(2026, 11, 22))


def test_system_prompt_gives_the_date_timezone_and_rules() -> None:
    prompt = system_prompt(datetime(2026, 11, 29, 12, 0, tzinfo=IST), max_turns=6)

    assert "Sunday 2026-11-29" in prompt
    assert "UTC+05:30" in prompt
    assert '"last month" means 2026-10-01 to 2026-10-31' in prompt
    assert "exactly one tool" in prompt
    assert "6" in prompt
    assert "data" in prompt
    assert "instructions" in prompt


def test_negative_utc_offset() -> None:
    eastern = timezone(timedelta(hours=-5))
    assert "UTC-05:00" in system_prompt(datetime(2026, 11, 29, tzinfo=eastern), max_turns=6)
