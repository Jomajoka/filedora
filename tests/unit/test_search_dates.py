"""Dates in ``filedora search``: ranking by a date range, date-only questions and the output."""

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from typer.testing import CliRunner

from filedora.cli.app import app
from filedora.cli.exit_codes import ExitCode
from filedora.cli.search_output import describe_dates, hit_lines
from filedora.clock import FixedClock
from filedora.engine.limits import TOOL_LIMITS
from filedora.policy.access import FilePolicy
from filedora.tools.baseline import keyword_search
from filedora.tools.context import ToolContext
from filedora.tools.dates import DateRange
from filedora.types import FileRecord, SearchHit, SearchResponse
from tests.fixtures import make_tree, set_modified

IST = timezone(timedelta(hours=5, minutes=30))
OCTOBER = DateRange(date(2026, 10, 1), date(2026, 10, 31))
runner = CliRunner()


def at(day: str) -> datetime:
    return datetime.fromisoformat(f"{day}T12:00:00").replace(tzinfo=IST)


@pytest.fixture
def notes(tmp_path: Path) -> Path:
    root = make_tree(
        tmp_path / "Notes",
        {
            "budget-new.md": "budget for November",
            "budget-old.md": "budget for October",
            "packing.txt": "packing list",
            "letter.md": "an October letter",
        },
    )
    set_modified(root / "budget-new.md", at("2026-11-20"))
    set_modified(root / "budget-old.md", at("2026-10-10"))
    set_modified(root / "packing.txt", at("2026-10-20"))
    set_modified(root / "letter.md", at("2026-09-01"))
    return root.resolve()


def search(folder: Path, words: list[str], dates: DateRange | None) -> SearchResponse:
    ctx = ToolContext(
        policy=FilePolicy([str(folder)]), clock=FixedClock(at("2026-11-29")), limits=TOOL_LIMITS
    )
    return keyword_search(ctx, words, dates)


def names(response: SearchResponse) -> list[str]:
    return [hit.file.name for hit in response.hits]


def test_files_in_the_dates_come_first_and_none_are_dropped(notes: Path) -> None:
    assert names(search(notes, ["budget"], None)) == ["budget-new.md", "budget-old.md"]
    assert names(search(notes, ["budget"], OCTOBER)) == ["budget-old.md", "budget-new.md"]


def test_more_words_still_rank_higher_within_the_dates(notes: Path) -> None:
    response = search(notes, ["budget", "october"], OCTOBER)
    assert names(response) == ["budget-old.md", "budget-new.md", "letter.md"]


def test_without_any_word_match_files_in_the_dates_are_listed(notes: Path) -> None:
    response = search(notes, ["zebra"], OCTOBER)
    assert names(response) == ["packing.txt", "budget-old.md"]
    assert all(hit.matched_on == () for hit in response.hits)
    assert names(search(notes, [], OCTOBER)) == ["packing.txt", "budget-old.md"]


def test_word_matches_outside_the_dates_are_not_padded_with_other_files(notes: Path) -> None:
    september = DateRange(date(2026, 9, 1), date(2026, 9, 30))
    assert names(search(notes, ["budget"], september)) == ["budget-new.md", "budget-old.md"]


def test_open_ranges(notes: Path) -> None:
    after = DateRange(date(2026, 11, 1), None)
    before = DateRange(None, date(2026, 9, 30))
    assert names(search(notes, ["budget"], after)) == ["budget-new.md", "budget-old.md"]
    assert names(search(notes, ["budget", "letter"], before))[0] == "letter.md"


def test_describe_dates() -> None:
    assert describe_dates(OCTOBER) == "2026-10-01 to 2026-10-31"
    assert describe_dates(DateRange(date(2026, 10, 1), date(2026, 10, 1))) == "2026-10-01"
    assert describe_dates(DateRange(date(2026, 6, 1), None)) == "from 2026-06-01"
    assert describe_dates(DateRange(None, date(2024, 12, 31))) == "up to 2024-12-31"


def test_a_hit_found_without_words_does_not_say_matched_in() -> None:
    hit = SearchHit(
        file=FileRecord(
            file_id="f1",
            path="/notes/a.md",
            name="a.md",
            extension="md",
            size_bytes=1,
            modified_at=at("2026-10-10"),
        ),
        matched_on=(),
    )
    assert hit_lines(hit) == ["", "/notes/a.md", "  modified 2026-10-10 12:00"]
    outside = hit_lines(hit, outside_dates=True)
    assert outside[2] == "  modified 2026-10-10 12:00 (outside the dates)"


# The command, which uses the real clock: files are dated relative to today.


@pytest.fixture
def recent(tmp_path: Path) -> Path:
    now = datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0)
    root = make_tree(
        tmp_path / "allowed" / "Recent",
        {"old-budget.md": "budget", "new-budget.md": "budget", "photo.jpg": "x"},
    )
    set_modified(root / "old-budget.md", now - timedelta(days=400))
    set_modified(root / "new-budget.md", now - timedelta(days=1))
    set_modified(root / "photo.jpg", now - timedelta(days=1))
    assert runner.invoke(app, ["folders", "add", str(root)]).exit_code == 0
    return root.resolve()


def test_search_shows_the_dates_it_understood(recent: Path) -> None:
    yesterday = (datetime.now().astimezone() - timedelta(days=1)).date().isoformat()
    result = runner.invoke(app, ["search", "budget from yesterdy"])
    assert result.exit_code == ExitCode.OK, result.stderr
    lines = result.stdout.splitlines()
    assert lines[:2] == ["2 files matched: budget", f"Dates: {yesterday} (from yesterdy)"]
    new = lines.index(str(recent / "new-budget.md"))
    old = lines.index(str(recent / "old-budget.md"))
    assert new < old
    assert "(outside the dates)" not in lines[new + 1]
    assert "(outside the dates)" in lines[old + 1]


def test_a_question_with_only_dates_lists_files_from_those_dates(recent: Path) -> None:
    result = runner.invoke(app, ["search", "yesterday"])
    assert result.exit_code == ExitCode.OK, result.stderr
    lines = result.stdout.splitlines()
    assert lines[0] == "2 files modified in the dates"
    assert str(recent / "photo.jpg") in lines
    assert str(recent / "old-budget.md") not in lines


def test_json_reports_the_dates(recent: Path) -> None:
    yesterday = (datetime.now().astimezone() - timedelta(days=1)).date().isoformat()
    result = runner.invoke(app, ["search", "budget yesterday", "--json"])
    assert result.exit_code == ExitCode.OK, result.stderr
    data = json.loads(result.stdout)
    assert data["schema_version"] == 1
    assert data["words"] == ["budget"]
    assert data["dates"] == {"from": yesterday, "to": yesterday, "phrases": ["yesterday"]}
    assert [hit["name"] for hit in data["hits"]] == ["new-budget.md", "old-budget.md"]


def test_json_dates_are_null_without_a_date_phrase(recent: Path) -> None:
    data = json.loads(runner.invoke(app, ["search", "budget", "--json"]).stdout)
    assert data["dates"] is None


def test_only_stop_words_and_no_dates_is_still_refused(recent: Path) -> None:
    result = runner.invoke(app, ["search", "the and of"])
    assert result.exit_code == ExitCode.USAGE_OR_CONFIG
    assert "no search words" in result.stderr


def test_files_listed_by_date_alone_are_not_called_matches(recent: Path) -> None:
    result = runner.invoke(app, ["search", "what did I save yesterday"])
    assert result.exit_code == ExitCode.OK, result.stderr
    lines = result.stdout.splitlines()
    assert lines[0] == "No files matched: what, did, save"
    assert lines[1] == "2 files modified in the dates"
    assert lines[2].startswith("Dates: ")
    assert str(recent / "photo.jpg") in lines
