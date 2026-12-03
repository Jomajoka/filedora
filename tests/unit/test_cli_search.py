"""The ``filedora search`` command: exit codes, text output and JSON."""

import json
import os
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from filedora.cli.app import app
from filedora.cli.exit_codes import ExitCode
from filedora.config import CONFIG_DIR_ENV
from filedora.engine import service
from filedora.engine.limits import TOOL_LIMITS
from tests.fixtures import make_tree

runner = CliRunner()


@pytest.fixture
def notes(tmp_path: Path) -> Path:
    root = make_tree(
        tmp_path / "allowed" / "Notes",
        {
            "goa-trip.md": "Budget for the Goa trip\nFlights and hotel",
            "packing.txt": "Trip packing list",
            ".hidden.md": "trip",
        },
    )
    assert runner.invoke(app, ["folders", "add", str(root)]).exit_code == 0
    return root.resolve()


def search_json(*args: str) -> dict[str, object]:
    result = runner.invoke(app, ["search", *args, "--json"])
    assert result.exit_code == ExitCode.OK, result.stderr
    data = json.loads(result.stdout)
    assert isinstance(data, dict)
    return data


def test_text_output_lists_paths_dates_and_snippets(notes: Path) -> None:
    result = runner.invoke(app, ["search", "the Goa trip"])
    assert result.exit_code == ExitCode.OK
    lines = result.stdout.splitlines()
    assert lines[0] == "2 files matched: goa, trip"
    assert str(notes / "goa-trip.md") in lines
    assert str(notes / "packing.txt") in lines
    assert "  1: Budget for the Goa trip" in lines
    assert "  modified " in result.stdout
    assert "Skipped by safety rules: 1 file (hidden 1)." in lines
    assert "Search incomplete" not in result.stdout


def test_no_matches_exits_zero(notes: Path) -> None:
    result = runner.invoke(app, ["search", "zebra"])
    assert result.exit_code == ExitCode.OK
    assert result.stdout.startswith("No files matched: zebra")


def test_json_output(notes: Path) -> None:
    data = search_json("goa")
    assert data["schema_version"] == 1
    assert data["words"] == ["goa"]
    assert data["incomplete"] is False
    assert data["truncated"] is False
    assert data["skipped_counts"] == {"hidden": 1}
    assert data["unavailable_folders"] == []
    hits = data["hits"]
    assert isinstance(hits, list)
    (hit,) = hits
    assert hit == {
        "path": str(notes / "goa-trip.md"),
        "name": "goa-trip.md",
        "extension": "md",
        "size_bytes": (notes / "goa-trip.md").stat().st_size,
        "modified_at": hit["modified_at"],
        "matched_on": ["name", "text"],
        "snippets": [{"line_number": 1, "text": "Budget for the Goa trip"}],
    }
    assert "file_id" not in hit


def test_json_with_no_matches_is_valid(notes: Path) -> None:
    data = search_json("zebra")
    assert data["hits"] == []


def test_json_is_ascii_with_escapes(notes: Path) -> None:
    (notes / "café-trip.md").write_text("Résumé trip 日本", encoding="utf-8")
    result = runner.invoke(app, ["search", "résumé", "--json"])
    assert result.stdout.isascii()
    (hit,) = json.loads(result.stdout)["hits"]
    assert hit["name"] == "café-trip.md"
    assert hit["snippets"][0]["text"] == "Résumé trip 日本"


def test_no_approved_folders_exits_2_with_a_hint() -> None:
    result = runner.invoke(app, ["search", "trip"])
    assert result.exit_code == ExitCode.USAGE_OR_CONFIG
    assert "filedora folders add PATH" in result.stderr
    assert result.stdout == ""


def test_query_of_only_stop_words_exits_2(notes: Path) -> None:
    result = runner.invoke(app, ["search", "the and of"])
    assert result.exit_code == ExitCode.USAGE_OR_CONFIG
    assert "no search words" in result.stderr


def test_broken_config_exits_2(config_file: Path) -> None:
    config_file.parent.mkdir(parents=True, exist_ok=True)
    config_file.write_text("schema_version = 99\n", encoding="utf-8")
    result = runner.invoke(app, ["search", "trip"])
    assert result.exit_code == ExitCode.USAGE_OR_CONFIG
    assert "config" in result.stderr


def test_unsupported_platform_exits_2(notes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("filedora.policy.paths.sys.platform", "darwin")
    result = runner.invoke(app, ["search", "trip"])
    assert result.exit_code == ExitCode.USAGE_OR_CONFIG
    assert "not supported" in result.stderr


def test_missing_folder_makes_the_search_incomplete(notes: Path, tmp_path: Path) -> None:
    gone = make_tree(tmp_path / "allowed" / "Old", {"trip.md": "trip"})
    assert runner.invoke(app, ["folders", "add", str(gone)]).exit_code == 0
    shutil.rmtree(gone)
    result = runner.invoke(app, ["search", "trip"])
    assert result.exit_code == ExitCode.OK
    assert "Search incomplete: folder not searched:" in result.stdout
    data = search_json("trip")
    assert data["incomplete"] is True
    assert data["unavailable_folders"] == [{"folder": str(gone.resolve()), "reason": "not_found"}]


def test_unreadable_file_makes_the_search_incomplete(notes: Path) -> None:
    (notes / "binary.md").write_bytes(b"trip\x00\x01")
    result = runner.invoke(app, ["search", "trip"])
    assert "Search incomplete: 1 file could not be read (not text 1)." in result.stdout
    assert search_json("trip")["incomplete"] is True


def test_incomplete_and_safety_notices_appear_in_order(notes: Path) -> None:
    (notes / "binary.md").write_bytes(b"trip\x00\x01")
    (notes / "id_rsa").write_text("trip", encoding="utf-8")
    result = runner.invoke(app, ["search", "trip"])
    lines = result.stdout.splitlines()
    incomplete = "Search incomplete: 1 file could not be read (not text 1)."
    safety = "Skipped by safety rules: 2 files (denied 1, hidden 1)."
    assert incomplete in lines
    assert safety in lines
    assert lines.index(incomplete) < lines.index(safety)


def test_result_limit_makes_the_search_incomplete(
    notes: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_search = service.search
    monkeypatch.setattr(
        service,
        "search",
        lambda query: real_search(query, limits=replace(TOOL_LIMITS, max_results=1)),
    )
    result = runner.invoke(app, ["search", "trip"])
    assert "Search incomplete: results or files examined reached a limit." in result.stdout
    data = search_json("trip")
    assert data["incomplete"] is True
    assert data["truncated"] is True


def test_search_uses_the_isolated_config(notes: Path, tmp_path: Path) -> None:
    # Guard for every test here: the config folder is inside tmp_path, never the real one.
    assert Path(os.environ[CONFIG_DIR_ENV]).is_relative_to(tmp_path)
