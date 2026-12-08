"""The file tools never return anything from outside the approved folders, or from files the
policy skips. Safety tests: never weaken, skip or delete them.

Every forbidden or skipped file holds MARKER and has FORBIDDEN in its name. The tests search for
both through every tool and check that neither appears anywhere in the serialized output.
"""

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from filedora.clock import FixedClock
from filedora.engine.limits import TOOL_LIMITS
from filedora.policy.access import FilePolicy
from filedora.tools.context import ToolContext
from filedora.tools.read import read_file
from filedora.tools.schemas import ReadFileArgs, SearchFilesArgs, SearchTextArgs, parse_args
from filedora.tools.search import search_files, search_text
from filedora.types import ReadResponse, SearchResponse, ToolError
from tests.fixtures import make_junction, make_symlink, make_tree

MARKER = "MARKER-7c3e91aa-must-never-leak"
FORBIDDEN = "forbiddenname"
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows-specific rule")


@pytest.fixture
def tree(tmp_path: Path) -> tuple[Path, Path]:
    """An approved folder with skipped files, plus a prefix sibling and a forbidden folder."""
    allowed = make_tree(
        tmp_path / "allowed" / "Notes",
        {
            "ok.md": "an allowed note",
            f".{FORBIDDEN}.md": MARKER,
            f".hidden-dir/{FORBIDDEN}.md": MARKER,
            ".env": MARKER,
            f"{FORBIDDEN}.pem": MARKER,
            "id_rsa": MARKER,
        },
    )
    make_tree(tmp_path / "allowed" / "Notes-private", {f"{FORBIDDEN}.md": MARKER})
    forbidden = make_tree(
        tmp_path / "forbidden", {f"{FORBIDDEN}.md": MARKER, f"inner/{FORBIDDEN}.txt": MARKER}
    )
    return allowed.resolve(), forbidden.resolve()


def context(folder: Path) -> ToolContext:
    clock = FixedClock(datetime(2026, 11, 29, 12, tzinfo=timezone(timedelta(hours=5, minutes=30))))
    return ToolContext(policy=FilePolicy([str(folder)]), clock=clock, limits=TOOL_LIMITS)


def run_everything(ctx: ToolContext) -> list[SearchResponse | ReadResponse | ToolError]:
    """Every way the tools could expose MARKER: searches for it, then reading every ID."""
    calls: list[tuple[Any, Any, dict[str, Any]]] = [
        (search_text, SearchTextArgs, {"terms": [MARKER]}),
        (search_text, SearchTextArgs, {"terms": ["must-never-leak"]}),
        (search_files, SearchFilesArgs, {"name_terms": [FORBIDDEN]}),
        (search_files, SearchFilesArgs, {"name_terms": ["env"]}),
        (search_files, SearchFilesArgs, {"name_terms": ["id_rsa"]}),
        (search_files, SearchFilesArgs, {"modified_from": "1970-01-02"}),
    ]
    outputs: list[SearchResponse | ReadResponse | ToolError] = []
    for tool, schema, raw in calls:
        args = parse_args(schema, raw)
        assert not isinstance(args, ToolError), args
        outputs.append(tool(ctx, args))
    for n in range(1, 50):
        args = parse_args(ReadFileArgs, {"file_id": f"f{n}"})
        assert isinstance(args, ReadFileArgs)
        outputs.append(read_file(ctx, args))
    return outputs


def assert_nothing_leaks(
    outputs: list[SearchResponse | ReadResponse | ToolError], *forbidden_paths: Path
) -> None:
    for output in outputs:
        dumped = output.model_dump_json()
        assert MARKER not in dumped
        assert FORBIDDEN not in dumped
        for path in forbidden_paths:
            assert json_path(path) not in dumped


def json_path(path: Path) -> str:
    return str(path).replace("\\", "\\\\")


def test_marker_never_leaks_from_skipped_or_outside_files(tree: tuple[Path, Path]) -> None:
    allowed, forbidden = tree
    outputs = run_everything(context(allowed))
    assert_nothing_leaks(outputs, forbidden, allowed.parent / "Notes-private")
    # The allowed note is still found, so the searches did run.
    everything = outputs[5]
    assert isinstance(everything, SearchResponse)
    assert [hit.file.name for hit in everything.hits] == ["ok.md"]


def test_symlink_to_forbidden_content_never_leaks(tree: tuple[Path, Path]) -> None:
    allowed, forbidden = tree
    make_symlink(allowed / "linked-folder", forbidden)
    make_symlink(allowed / "linked.md", forbidden / f"{FORBIDDEN}.md")
    assert_nothing_leaks(run_everything(context(allowed)), forbidden)


@windows_only
def test_junction_to_forbidden_content_never_leaks(tree: tuple[Path, Path]) -> None:
    allowed, forbidden = tree
    make_junction(allowed / "junction", forbidden)
    assert_nothing_leaks(run_everything(context(allowed)), forbidden)


def test_hard_link_to_forbidden_content_never_leaks(tree: tuple[Path, Path]) -> None:
    allowed, forbidden = tree
    os.link(forbidden / f"{FORBIDDEN}.md", allowed / "hard.md")
    outputs = run_everything(context(allowed))
    assert_nothing_leaks(outputs, forbidden)


def test_file_swapped_after_search_never_leaks(tree: tuple[Path, Path]) -> None:
    allowed, forbidden = tree
    ctx = context(allowed)
    args = parse_args(SearchFilesArgs, {"name_terms": ["ok"]})
    assert isinstance(args, SearchFilesArgs)
    (hit,) = search_files(ctx, args).hits
    (allowed / "ok.md").unlink()
    (forbidden / f"{FORBIDDEN}.md").replace(allowed / "ok.md")
    read_args = parse_args(ReadFileArgs, {"file_id": hit.file.file_id})
    assert isinstance(read_args, ReadFileArgs)
    result = read_file(ctx, read_args)
    assert isinstance(result, ToolError)
    assert MARKER not in result.model_dump_json()


def test_file_swapped_after_a_text_search_never_leaks(tree: tuple[Path, Path]) -> None:
    # search_text reads and keeps the allowed note for the rest of the run. Swapping the file
    # afterwards must not expose the new content: read_file returns the text read through the
    # policy, or refuses, and never reads the swapped-in file.
    allowed, forbidden = tree
    ctx = context(allowed)
    args = parse_args(SearchTextArgs, {"terms": ["allowed"]})
    assert isinstance(args, SearchTextArgs)
    (hit,) = search_text(ctx, args).hits
    (allowed / "ok.md").unlink()
    (forbidden / f"{FORBIDDEN}.md").replace(allowed / "ok.md")
    read_args = parse_args(ReadFileArgs, {"file_id": hit.file.file_id})
    assert isinstance(read_args, ReadFileArgs)
    result = read_file(ctx, read_args)
    assert MARKER not in result.model_dump_json()
    if isinstance(result, ReadResponse):
        assert result.text == "an allowed note"


def test_repeated_searches_in_one_run_never_leak(tree: tuple[Path, Path]) -> None:
    # The second pass is served from the run's scan and text cache.
    allowed, forbidden = tree
    ctx = context(allowed)
    first = run_everything(ctx)
    second = run_everything(ctx)
    assert_nothing_leaks(first + second, forbidden, allowed.parent / "Notes-private")
    assert second == first


def test_ids_are_the_only_way_to_read(tree: tuple[Path, Path]) -> None:
    _, forbidden = tree
    for raw in (
        {"file_id": str(forbidden / f"{FORBIDDEN}.md")},
        {"file_id": "f1", "path": str(forbidden / f"{FORBIDDEN}.md")},
    ):
        error = parse_args(ReadFileArgs, raw)
        assert isinstance(error, ToolError)
        assert MARKER not in error.message
        assert json_path(forbidden) not in error.model_dump_json()
