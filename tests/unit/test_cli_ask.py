"""The ``filedora ask`` command: exit codes, text output, JSON and the ``--verbose`` trace.

Ollama is replaced by :class:`tests.fake_ollama.FakeOllama`; the real client code still runs.
"""

import json
import os
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from filedora.cli.app import app
from filedora.cli.exit_codes import ExitCode
from filedora.config import CONFIG_DIR_ENV, Config, ModelSettings, save_config
from filedora.engine.limits import MAX_TURNS
from tests.fake_ollama import DEFAULT_MODEL, ChatReply, FakeOllama, call, installed
from tests.fixtures import make_tree

runner = CliRunner()


@pytest.fixture
def notes(tmp_path: Path, config_file: Path) -> Path:
    root = make_tree(
        tmp_path / "allowed" / "Notes",
        {
            "household-budget.md": "The household budget\nRent and groceries",
            "trip.txt": "Goa trip",
            ".hidden.md": "budget",
        },
    ).resolve()
    save_config(
        Config(schema_version=1, folders=(str(root),), model=ModelSettings(name=DEFAULT_MODEL)),
        config_file,
    )
    return root


def ollama(
    monkeypatch: pytest.MonkeyPatch,
    replies: list[ChatReply],
    models: list[dict[str, Any]] | None = None,
) -> FakeOllama:
    fake = FakeOllama(replies=replies) if models is None else FakeOllama(models, replies)
    return fake.install(monkeypatch)


FOUND: list[ChatReply] = [
    call("search_text", terms=["budget"]),
    call("finish", file_ids=["f1"], note="This one lists the rent."),
]


def ask_json(*args: str, code: ExitCode = ExitCode.OK) -> dict[str, Any]:
    result = runner.invoke(app, ["ask", *args, "--json"])
    assert result.exit_code == code, result.stderr
    data = json.loads(result.stdout)
    assert isinstance(data, dict)
    return data


# --- Results ----------------------------------------------------------------------------------


def test_text_output_lists_files_and_the_labelled_note(
    notes: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ollama(monkeypatch, FOUND)
    result = runner.invoke(app, ["ask", "where is my budget?"])
    assert result.exit_code == ExitCode.OK, result.stderr
    lines = result.stdout.splitlines()
    assert lines[0] == "Found 1 file:"
    assert str(notes / "household-budget.md") in lines
    assert "  1: The household budget" in lines
    assert "Note from the model: This one lists the rent." in lines
    assert "Skipped by safety rules: 1 file (hidden 1)." in lines
    assert "Search incomplete" not in result.stdout
    assert result.stderr == ""


def test_no_matches_exits_zero(notes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ollama(monkeypatch, [call("search_text", terms=["zebra"]), call("finish", file_ids=[])])
    result = runner.invoke(app, ["ask", "where are my zebra photos?"])
    assert result.exit_code == ExitCode.OK
    assert result.stdout.splitlines()[0] == "No matching files found."
    assert "Note from the model" not in result.stdout


def test_json_output(notes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ollama(monkeypatch, FOUND)
    data = ask_json("where is my budget?")
    assert data["schema_version"] == 1
    assert data["status"] == "ok"
    assert data["model"] == {"name": DEFAULT_MODEL, "digest": installed()["digest"]}
    assert data["note_from_model"] == "This one lists the rent."
    assert data["incomplete"] is False
    assert data["warnings"] == []
    assert data["skipped_counts"] == {"hidden": 1}
    assert data["stats"]["turns"] == 2
    assert data["stats"]["tool_calls"] == 2
    (hit,) = data["hits"]
    assert hit["path"] == str(notes / "household-budget.md")
    assert hit["matched_on"] == ["text"]  # search_text matches contents only
    assert "file_id" not in hit
    assert list(data) == [
        "schema_version",
        "status",
        "model",
        "hits",
        "note_from_model",
        "incomplete",
        "warnings",
        "skipped_counts",
        "stats",
    ]


def test_json_without_a_note_has_null(notes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ollama(monkeypatch, [call("search_text", terms=["budget"]), call("finish", file_ids=["f1"])])
    assert ask_json("budget?")["note_from_model"] is None


def test_unreadable_file_makes_the_answer_incomplete(
    notes: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (notes / "binary.md").write_bytes(b"budget\x00\x01")
    ollama(monkeypatch, FOUND)
    result = runner.invoke(app, ["ask", "budget?"])
    assert "Search incomplete: 1 file could not be read (not text 1)." in result.stdout

    ollama(monkeypatch, FOUND)
    data = ask_json("budget?")
    assert data["incomplete"] is True
    assert data["warnings"] == ["files_missed"]


def test_missing_folder_makes_the_answer_incomplete(
    notes: Path, tmp_path: Path, config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gone = str(tmp_path / "allowed" / "Gone")
    save_config(
        Config(
            schema_version=1, folders=(str(notes), gone), model=ModelSettings(name=DEFAULT_MODEL)
        ),
        config_file,
    )
    ollama(monkeypatch, FOUND)
    result = runner.invoke(app, ["ask", "budget?"])
    assert result.exit_code == ExitCode.OK
    assert "Search incomplete: some approved folders could not be searched." in result.stdout


# --- The model --------------------------------------------------------------------------------


def test_model_option_is_used_for_this_run(notes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = ollama(monkeypatch, FOUND, models=[installed(), installed("other:1b")])
    data = ask_json("budget?", "--model", "other:1b")
    assert data["model"]["name"] == "other:1b"
    assert {body["model"] for body in fake.chat_bodies} == {"other:1b"}


def test_name_without_a_tag_finds_latest(
    notes: Path, config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = ollama(monkeypatch, FOUND, models=[installed("example:latest")])
    data = ask_json("budget?", "--model", "example")
    assert data["model"]["name"] == "example:latest"
    assert {body["model"] for body in fake.chat_bodies} == {"example:latest"}


@pytest.mark.parametrize(
    ("models", "message"),
    [
        ([installed(remote=True)], "remote server"),
        ([installed(capabilities=("completion",))], "does not support tool calling"),
        ([installed("other:1b")], "not installed"),
    ],
)
def test_refused_model_exits_3_with_the_reason(
    notes: Path, monkeypatch: pytest.MonkeyPatch, models: list[dict[str, Any]], message: str
) -> None:
    ollama(monkeypatch, [], models=models)
    result = runner.invoke(app, ["ask", "budget?"])
    assert result.exit_code == ExitCode.MODEL_UNAVAILABLE
    assert message in result.stderr
    assert result.stdout == ""


def test_ollama_not_running_exits_3(notes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    FakeOllama(unreachable=True).install(monkeypatch)
    result = runner.invoke(app, ["ask", "budget?"])
    assert result.exit_code == ExitCode.MODEL_UNAVAILABLE
    assert "Could not reach Ollama" in result.stderr


# --- Runs that end without an answer ----------------------------------------------------------


def test_step_limit_exits_4(notes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ollama(monkeypatch, [call("search_text", terms=["budget"])] * MAX_TURNS)
    result = runner.invoke(app, ["ask", "budget?"])
    assert result.exit_code == ExitCode.AGENT_STOPPED
    assert f"within {MAX_TURNS} steps" in result.stderr
    assert result.stdout == ""


def test_invalid_model_output_exits_4(notes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ollama(monkeypatch, [{"content": "I think it is in Documents."}] * 3)
    result = runner.invoke(app, ["ask", "budget?"])
    assert result.exit_code == ExitCode.AGENT_STOPPED
    assert "did not give a valid answer" in result.stderr


def test_model_timeout_exits_4(notes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ollama(monkeypatch, [httpx.ReadTimeout("slow")])
    result = runner.invoke(app, ["ask", "budget?"])
    assert result.exit_code == ExitCode.AGENT_STOPPED
    assert "did not finish in time" in result.stderr


def test_model_error_during_the_run_exits_3(notes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ollama(monkeypatch, [call("search_text", terms=["budget"]), httpx.Response(500)])
    result = runner.invoke(app, ["ask", "budget?"])
    assert result.exit_code == ExitCode.MODEL_UNAVAILABLE
    assert "stopped answering" in result.stderr


def test_json_is_printed_for_a_run_that_stopped(
    notes: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ollama(monkeypatch, [call("search_text", terms=["budget"])] * MAX_TURNS)
    data = ask_json("budget?", code=ExitCode.AGENT_STOPPED)
    assert data["status"] == "step_limit"
    assert data["hits"] == []
    assert data["stats"]["turns"] == MAX_TURNS


# --- Usage and config errors ------------------------------------------------------------------


def test_no_model_set_exits_2_with_a_hint(
    notes: Path, config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save_config(Config(schema_version=1, folders=(str(notes),)), config_file)
    ollama(monkeypatch, [])
    result = runner.invoke(app, ["ask", "budget?"])
    assert result.exit_code == ExitCode.USAGE_OR_CONFIG
    assert "filedora model set NAME" in result.stderr


def test_no_approved_folders_exits_2_with_a_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    ollama(monkeypatch, [])
    result = runner.invoke(app, ["ask", "budget?"])
    assert result.exit_code == ExitCode.USAGE_OR_CONFIG
    assert "filedora folders add PATH" in result.stderr


@pytest.mark.parametrize("question", ["", "   "])
def test_empty_question_exits_2(
    notes: Path, monkeypatch: pytest.MonkeyPatch, question: str
) -> None:
    ollama(monkeypatch, [])
    result = runner.invoke(app, ["ask", question])
    assert result.exit_code == ExitCode.USAGE_OR_CONFIG
    assert "empty" in result.stderr


def test_empty_model_option_exits_2(notes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ollama(monkeypatch, [])
    result = runner.invoke(app, ["ask", "budget?", "--model", " "])
    assert result.exit_code == ExitCode.USAGE_OR_CONFIG


def test_broken_config_exits_2(config_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config_file.parent.mkdir(parents=True, exist_ok=True)
    config_file.write_text("schema_version = 99\n", encoding="utf-8")
    ollama(monkeypatch, [])
    result = runner.invoke(app, ["ask", "budget?"])
    assert result.exit_code == ExitCode.USAGE_OR_CONFIG
    assert "config" in result.stderr


# --- --verbose --------------------------------------------------------------------------------


def test_verbose_prints_one_line_per_step_to_stderr(
    notes: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ollama(monkeypatch, [{"content": "hmm"}, *FOUND])
    result = runner.invoke(app, ["ask", "budget?", "--verbose"])
    assert result.exit_code == ExitCode.OK, result.stderr
    lines = result.stderr.splitlines()
    assert re.fullmatch(r"step 1: no valid tool call, invalid output, \d+ ms", lines[0])
    assert re.fullmatch(r"step 2: search_text, 1 argument, ok, \d+ ms", lines[1])
    assert re.fullmatch(r"step 3: finish, 2 arguments, ok, \d+ ms", lines[2])
    assert re.fullmatch(
        r"3 model requests, 2 tool calls, 1 invalid reply, 1 repair, \d+\.\d s", lines[3]
    )
    assert len(lines) == 4
    assert "step " not in result.stdout


def test_ask_uses_the_isolated_config(notes: Path, tmp_path: Path) -> None:
    # Guard for every test here: the config folder is inside tmp_path, never the real one.
    assert Path(os.environ[CONFIG_DIR_ENV]).is_relative_to(tmp_path)
