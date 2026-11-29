"""The ``filedora folders`` commands."""

import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from filedora.cli.app import app
from filedora.cli.exit_codes import ExitCode
from filedora.config import load_config

runner = CliRunner()


@pytest.fixture
def notes(tmp_path: Path) -> Path:
    path = tmp_path / "allowed" / "Notes"
    path.mkdir(parents=True)
    return path


def test_list_with_no_folders() -> None:
    result = runner.invoke(app, ["folders", "list"])
    assert result.exit_code == ExitCode.OK
    assert "No approved folders" in result.stdout


def test_add_then_list(notes: Path, config_file: Path) -> None:
    result = runner.invoke(app, ["folders", "add", str(notes)])
    assert result.exit_code == ExitCode.OK
    assert "Approved:" in result.stdout
    assert load_config(config_file).folders == (str(notes.resolve()),)

    listed = runner.invoke(app, ["folders", "list"])
    assert listed.exit_code == ExitCode.OK
    assert listed.stdout.strip() == str(notes.resolve())


def test_add_twice_is_not_duplicated(notes: Path, config_file: Path) -> None:
    runner.invoke(app, ["folders", "add", str(notes)])
    result = runner.invoke(app, ["folders", "add", str(notes)])
    assert result.exit_code == ExitCode.OK
    assert "Already approved" in result.stdout
    assert len(load_config(config_file).folders) == 1


def test_overlapping_folders_are_allowed(notes: Path, config_file: Path) -> None:
    school = notes / "School"
    school.mkdir()
    assert runner.invoke(app, ["folders", "add", str(notes)]).exit_code == ExitCode.OK
    assert runner.invoke(app, ["folders", "add", str(school)]).exit_code == ExitCode.OK
    assert len(load_config(config_file).folders) == 2


def test_refused_folder_exits_2_and_changes_nothing(home: Path, config_file: Path) -> None:
    result = runner.invoke(app, ["folders", "add", str(home)])
    assert result.exit_code == ExitCode.USAGE_OR_CONFIG
    assert "refused" in result.stderr
    assert result.stdout == ""
    assert not config_file.exists()


def test_remove(notes: Path, config_file: Path) -> None:
    runner.invoke(app, ["folders", "add", str(notes)])
    result = runner.invoke(app, ["folders", "remove", str(notes)])
    assert result.exit_code == ExitCode.OK
    assert "Removed:" in result.stdout
    assert load_config(config_file).folders == ()


def test_remove_folder_that_no_longer_exists(notes: Path, config_file: Path) -> None:
    runner.invoke(app, ["folders", "add", str(notes)])
    shutil.rmtree(notes)
    result = runner.invoke(app, ["folders", "remove", str(notes)])
    assert result.exit_code == ExitCode.OK
    assert load_config(config_file).folders == ()


def test_remove_unknown_folder_exits_2(notes: Path) -> None:
    result = runner.invoke(app, ["folders", "remove", str(notes)])
    assert result.exit_code == ExitCode.USAGE_OR_CONFIG
    assert "not approved" in result.stderr


@pytest.mark.parametrize("command", [["list"], ["add", "."], ["remove", "."]])
def test_invalid_config_exits_2_and_is_left_alone(config_file: Path, command: list[str]) -> None:
    config_file.parent.mkdir(parents=True)
    config_file.write_text("schema_version = 99\n", encoding="utf-8")
    result = runner.invoke(app, ["folders", *command])
    assert result.exit_code == ExitCode.USAGE_OR_CONFIG
    assert "config" in result.stderr
    assert config_file.read_text(encoding="utf-8") == "schema_version = 99\n"


def test_list_strips_terminal_escapes(config_file: Path, tmp_path: Path) -> None:
    hostile = str(tmp_path / "evil\x1b[2J\x1b]0;pwned\x07name")
    config_file.parent.mkdir(parents=True)
    config_file.write_text(
        f"schema_version = 1\nfolders = [{json.dumps(hostile)}]\n", encoding="utf-8"
    )
    result = runner.invoke(app, ["folders", "list"])
    assert result.exit_code == ExitCode.OK
    assert "\x1b" not in result.stdout
    assert "\x07" not in result.stdout
    assert "\\u001b" in result.stdout
