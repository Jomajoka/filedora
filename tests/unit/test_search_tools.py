"""search_files, search_text and read_file on generated dummy folders, with a fixed clock."""

import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from filedora.clock import FixedClock
from filedora.engine.limits import TOOL_LIMITS
from filedora.policy.access import FilePolicy
from filedora.tools.context import ToolContext, ToolLimits
from filedora.tools.read import read_file, split_lines
from filedora.tools.schemas import ReadFileArgs, SearchFilesArgs, SearchTextArgs, parse_args
from filedora.tools.search import search_files, search_text
from filedora.types import ReadResponse, SearchResponse, ToolError
from tests.fixtures import make_tree, set_modified

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=IST)


def at(day: str, time: str = "12:00:00") -> datetime:
    return datetime.fromisoformat(f"{day}T{time}").replace(tzinfo=IST)


@pytest.fixture
def notes(tmp_path: Path) -> Path:
    root = make_tree(
        tmp_path / "allowed" / "Notes",
        {
            "internship.md": "Internship interview with the design team\nAsk about start date\n",
            "internship-old.txt": "Old internship notes\n",
            "recipes/dal.md": "Dal recipe: lentils, turmeric, cumin\n",
            "budget/2026-budget.txt": "Budget for 2026\nRent\nBudget review in December\n",
            "photos/beach.jpg": "not really a photo",
            "README": "no extension",
        },
    )
    set_modified(root / "internship.md", at("2026-10-15"))
    set_modified(root / "internship-old.txt", at("2025-06-01"))
    set_modified(root / "recipes" / "dal.md", at("2026-11-28"))
    set_modified(root / "budget" / "2026-budget.txt", at("2026-11-01", "00:00:00"))
    set_modified(root / "photos" / "beach.jpg", at("2026-10-31", "23:59:59"))
    set_modified(root / "README", at("2026-01-01"))
    return root.resolve()


def context(*folders: Path, limits: ToolLimits = TOOL_LIMITS) -> ToolContext:
    return ToolContext(
        policy=FilePolicy([str(f) for f in folders]), clock=FixedClock(NOW), limits=limits
    )


def files(ctx: ToolContext, **raw: Any) -> SearchResponse:
    args = parse_args(SearchFilesArgs, raw)
    assert isinstance(args, SearchFilesArgs), args
    return search_files(ctx, args)


def text(ctx: ToolContext, **raw: Any) -> SearchResponse:
    args = parse_args(SearchTextArgs, raw)
    assert isinstance(args, SearchTextArgs), args
    return search_text(ctx, args)


def read(ctx: ToolContext, **raw: Any) -> ReadResponse | ToolError:
    args = parse_args(ReadFileArgs, raw)
    assert isinstance(args, ReadFileArgs), args
    return read_file(ctx, args)


def names(response: SearchResponse) -> list[str]:
    return [hit.file.name for hit in response.hits]


# search_files


def test_name_terms_are_case_insensitive_and_all_must_match(notes: Path) -> None:
    ctx = context(notes)
    assert names(files(ctx, name_terms=["INTERNSHIP"])) == ["internship.md", "internship-old.txt"]
    assert names(files(ctx, name_terms=["internship", "old"])) == ["internship-old.txt"]
    assert names(files(ctx, name_terms=["internship", "missing"])) == []


def test_name_terms_are_literal_not_patterns(notes: Path) -> None:
    ctx = context(notes)
    assert names(files(ctx, name_terms=["*.md"])) == []
    assert names(files(ctx, name_terms=["intern.*"])) == []


def test_extension_filter_combines_with_name_terms(notes: Path) -> None:
    ctx = context(notes)
    assert names(files(ctx, extensions=["jpg"])) == ["beach.jpg"]
    assert names(files(ctx, name_terms=["internship"], extensions=["txt"])) == [
        "internship-old.txt"
    ]


def test_search_files_covers_all_file_types_newest_first(notes: Path) -> None:
    response = files(context(notes), modified_from="2000-01-01")
    assert names(response) == [
        "dal.md",
        "2026-budget.txt",
        "beach.jpg",
        "internship.md",
        "README",
        "internship-old.txt",
    ]
    assert response.truncated is False


def test_date_filters_are_inclusive_local_days(notes: Path) -> None:
    ctx = context(notes)
    # beach.jpg is 23:59:59 on Oct 31 and the budget 00:00:00 on Nov 1, local time.
    october = files(ctx, modified_from="2026-10-01", modified_to="2026-10-31")
    assert names(october) == ["beach.jpg", "internship.md"]
    november = files(ctx, modified_from="2026-11-01", modified_to="2026-11-30")
    assert names(november) == ["dal.md", "2026-budget.txt"]
    one_day = files(ctx, modified_from="2026-11-28", modified_to="2026-11-28")
    assert names(one_day) == ["dal.md"]


def test_dates_use_the_clock_timezone(notes: Path) -> None:
    # 2026-11-01 00:00 in India is still 2026-10-31 in UTC.
    utc = ToolContext(
        policy=FilePolicy([str(notes)]),
        clock=FixedClock(NOW.astimezone(UTC)),
        limits=TOOL_LIMITS,
    )
    assert "2026-budget.txt" in names(files(utc, modified_to="2026-10-31"))


def test_records_describe_the_file(notes: Path) -> None:
    (hit,) = files(context(notes), name_terms=["dal"]).hits
    assert hit.file.path == str(notes / "recipes" / "dal.md")
    assert hit.file.extension == "md"
    assert hit.file.size_bytes == (notes / "recipes" / "dal.md").stat().st_size
    assert hit.file.modified_at == at("2026-11-28")
    assert hit.file.modified_at.utcoffset() == timedelta(hours=5, minutes=30)
    assert hit.matched_on == ("name",)
    (readme,) = files(context(notes), name_terms=["readme"]).hits
    assert readme.file.extension == ""


def test_equal_times_are_ordered_by_path(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "allowed" / "Same", {"b.md": "x", "a.md": "x", "c/a.md": "x"})
    for path in root.rglob("*.md"):
        set_modified(path, at("2026-11-01"))
    hits = files(context(root.resolve()), extensions=["md"]).hits
    assert [Path(hit.file.path).relative_to(root.resolve()).as_posix() for hit in hits] == [
        "a.md",
        "b.md",
        "c/a.md",
    ]


def test_results_over_the_limit_are_truncated_and_said_so(notes: Path) -> None:
    ctx = context(notes, limits=replace(TOOL_LIMITS, max_results=2))
    response = files(ctx, modified_from="2000-01-01")
    assert names(response) == ["dal.md", "2026-budget.txt"]
    assert response.truncated is True
    smaller = files(context(notes), modified_from="2000-01-01", limit=1)
    assert names(smaller) == ["dal.md"]
    assert smaller.truncated is True


def test_limit_above_the_engine_limit_is_lowered(notes: Path) -> None:
    ctx = context(notes, limits=replace(TOOL_LIMITS, max_results=1))
    assert len(files(ctx, modified_from="2000-01-01", limit=100).hits) == 1


def test_scan_limit_marks_the_search_truncated(notes: Path) -> None:
    response = files(context(notes, limits=replace(TOOL_LIMITS, max_entries=2)), extensions=["md"])
    assert response.truncated is True


def test_deadline_marks_the_search_truncated(notes: Path) -> None:
    ctx = context(notes)
    ctx.deadline = ctx.monotonic() - 1
    assert files(ctx, extensions=["md"]).truncated is True
    assert text(ctx, terms=["budget"]).truncated is True


def test_skipped_files_are_counted_by_reason(notes: Path) -> None:
    make_tree(notes, {".hidden.md": "x", ".env": "x", "id_rsa": "x"})
    response = files(context(notes), extensions=["md"])
    assert response.skipped_counts == {"denied": 2, "hidden": 1}


def test_no_approved_folders_finds_nothing() -> None:
    response = files(context(), modified_from="2000-01-01")
    assert response.hits == ()
    assert response.truncated is False


# search_text


def test_text_terms_must_all_match_and_snippets_show_lines(notes: Path) -> None:
    response = text(context(notes), terms=["INTERVIEW", "design"])
    (hit,) = response.hits
    assert hit.file.name == "internship.md"
    assert hit.matched_on == ("text",)
    assert [(s.line_number, s.text) for s in hit.snippets] == [
        (1, "Internship interview with the design team")
    ]
    assert text(context(notes), terms=["interview", "missing"]).hits == ()


def test_text_search_only_reads_txt_and_md(notes: Path) -> None:
    assert text(context(notes), terms=["photo"]).hits == ()
    assert text(context(notes), terms=["extension"]).hits == ()


def test_text_search_extension_and_date_filters(notes: Path) -> None:
    ctx = context(notes)
    assert names(text(ctx, terms=["internship"])) == ["internship.md", "internship-old.txt"]
    assert names(text(ctx, terms=["internship"], extensions=["txt"])) == ["internship-old.txt"]
    assert names(text(ctx, terms=["internship"], modified_from="2026-01-01")) == ["internship.md"]


def test_text_results_rank_by_match_count_then_newest(tmp_path: Path) -> None:
    root = make_tree(
        tmp_path / "allowed" / "Rank",
        {
            "one.md": "budget",
            "three.md": "budget budget\nBUDGET",
            "two-new.md": "budget budget",
            "two-old.md": "budget budget",
        },
    )
    set_modified(root / "two-new.md", at("2026-11-02"))
    set_modified(root / "two-old.md", at("2026-11-01"))
    assert names(text(context(root.resolve()), terms=["budget"])) == [
        "three.md",
        "two-new.md",
        "two-old.md",
        "one.md",
    ]


def test_snippets_follow_the_limits(tmp_path: Path) -> None:
    root = make_tree(
        tmp_path / "allowed" / "Long",
        {"long.md": "\n".join(["hit " + "x" * 300] * 5)},
    )
    limits = replace(TOOL_LIMITS, max_snippets=2, max_snippet_chars=50)
    (hit,) = text(context(root.resolve(), limits=limits), terms=["hit"]).hits
    assert len(hit.snippets) == 2
    assert all(len(s.text) <= 50 and "hit" in s.text for s in hit.snippets)


def test_bad_encoding_and_binary_files_are_skipped_and_counted(notes: Path) -> None:
    (notes / "latin1.txt").write_bytes("budget café".encode("latin-1"))
    (notes / "binary.md").write_bytes(b"budget\x00\x01\x02")
    response = text(context(notes), terms=["budget"])
    assert names(response) == ["2026-budget.txt"]
    assert response.skipped_counts == {"not_text": 2}


def test_utf8_with_bom_and_crlf_is_searched(notes: Path) -> None:
    (notes / "windows.txt").write_bytes(b"\xef\xbb\xbfFirst\r\nBudget line\r\n")
    (hit,) = [h for h in text(context(notes), terms=["budget line"]).hits]
    assert [(s.line_number, s.text) for s in hit.snippets] == [(2, "Budget line")]


def test_files_over_the_size_limit_are_skipped_and_counted(notes: Path) -> None:
    (notes / "big.txt").write_text("budget " * 100, encoding="utf-8")
    limits = replace(TOOL_LIMITS, max_file_bytes=200)
    response = text(context(notes, limits=limits), terms=["budget"])
    assert names(response) == ["2026-budget.txt"]
    assert response.skipped_counts == {"too_large": 1}


def test_text_results_over_the_limit_are_truncated(notes: Path) -> None:
    ctx = context(notes, limits=replace(TOOL_LIMITS, max_results=1))
    response = text(ctx, terms=["internship"])
    assert names(response) == ["internship.md"]
    assert response.truncated is True


# file IDs and read_file


def test_file_ids_are_stable_within_a_run(notes: Path) -> None:
    ctx = context(notes)
    first = files(ctx, name_terms=["internship"]).hits
    again = text(ctx, terms=["internship"]).hits
    assert [h.file.file_id for h in first] == ["f1", "f2"]
    assert {h.file.name: h.file.file_id for h in again} == {
        h.file.name: h.file.file_id for h in first
    }
    assert context(notes).files.get("f1") is None


def test_read_returns_numbered_lines_from_a_search_result(notes: Path) -> None:
    ctx = context(notes)
    (hit,) = files(ctx, name_terms=["2026-budget"]).hits
    result = read(ctx, file_id=hit.file.file_id)
    assert isinstance(result, ReadResponse)
    assert result.text == "Budget for 2026\nRent\nBudget review in December"
    assert (result.start_line, result.line_count, result.total_lines) == (1, 3, 3)
    assert result.truncated is False
    assert result.file == hit.file


def test_read_from_a_start_line_with_a_line_limit(notes: Path) -> None:
    ctx = context(notes)
    (hit,) = files(ctx, name_terms=["2026-budget"]).hits
    result = read(ctx, file_id=hit.file.file_id, start_line=2, max_lines=1)
    assert isinstance(result, ReadResponse)
    assert (result.text, result.start_line, result.line_count) == ("Rent", 2, 1)
    assert result.truncated is True
    past_end = read(ctx, file_id=hit.file.file_id, start_line=4)
    assert isinstance(past_end, ToolError)
    assert past_end.code == "invalid_arguments"


def test_read_is_capped_by_lines_and_characters(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "allowed" / "Big", {"big.md": "\n".join(["line"] * 50)})
    limits = replace(TOOL_LIMITS, max_read_lines=10, max_read_chars=22)
    ctx = context(root.resolve(), limits=limits)
    (hit,) = files(ctx, extensions=["md"]).hits
    result = read(ctx, file_id=hit.file.file_id, max_lines=100)
    assert isinstance(result, ReadResponse)
    assert len(result.text) == 22
    assert result.text.startswith("line\nline\n")
    assert result.truncated is True
    assert result.total_lines == 50


def test_read_refuses_unknown_ids_and_non_text_files(notes: Path) -> None:
    ctx = context(notes)
    unknown = read(ctx, file_id="f1")
    assert isinstance(unknown, ToolError)
    assert unknown.code == "unknown_file_id"
    (photo,) = files(ctx, extensions=["jpg"]).hits
    not_text = read(ctx, file_id=photo.file.file_id)
    assert isinstance(not_text, ToolError)
    assert not_text.code == "not_text_file"


def test_read_refuses_a_file_that_changed_since_the_search(notes: Path) -> None:
    ctx = context(notes)
    (hit,) = files(ctx, name_terms=["dal"]).hits
    target = notes / "recipes" / "dal.md"
    # Save the way editors do: write a new file, then rename it over the old one. Deleting
    # first is not a reliable test: Linux can give the new file the old file's inode number,
    # and then the replacement is indistinguishable from the original (it is still a regular
    # file at an approved path, so reading it would not be a leak).
    replacement = notes / "recipes" / "dal.md.new"
    replacement.write_text("replaced", encoding="utf-8")
    os.replace(replacement, target)
    result = read(ctx, file_id=hit.file.file_id)
    assert isinstance(result, ToolError)
    assert result.code == "file_unavailable"
    assert str(notes) not in result.message


def test_empty_file_reads_as_no_lines(notes: Path) -> None:
    (notes / "empty.md").write_text("", encoding="utf-8")
    ctx = context(notes)
    (hit,) = files(ctx, name_terms=["empty"]).hits
    result = read(ctx, file_id=hit.file.file_id)
    assert isinstance(result, ReadResponse)
    assert (result.text, result.line_count, result.total_lines) == ("", 0, 0)


@pytest.mark.parametrize(
    ("raw", "lines"),
    [
        ("", []),
        ("a", ["a"]),
        ("a\n", ["a"]),
        ("a\r\nb\rc\n", ["a", "b", "c"]),
        ("a\n\nb", ["a", "", "b"]),
        ("a\x0bb\x1cc", ["a\x0bb\x1cc"]),
    ],
)
def test_split_lines_matches_editor_line_numbers(raw: str, lines: list[str]) -> None:
    assert split_lines(raw) == lines
