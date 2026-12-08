"""``filedora ask`` and ``filedora model set``: what is shown, saved and sent, and what is refused.

Safety tests: never weaken, skip or delete them.

- ``--verbose`` shows no question, search terms, paths, file text or model note.
- The question and file contents are never written to disk; ``--model`` is never saved.
- Nothing is sent to Ollama until the folders, the model name, the platform and the address
  have been checked; a refused model (cloud, not installed, no tool calling) never gets a chat
  request and is never saved.
- Text from files and from the model is sanitized before it reaches the terminal.
- What reaches Ollama never contains where the approved folder is.
"""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from filedora.cli.app import app
from filedora.cli.exit_codes import ExitCode
from filedora.config import Config, ModelSettings, save_config
from tests.fake_ollama import DEFAULT_MODEL, ChatReply, FakeOllama, call, installed
from tests.fixtures import make_tree

runner = CliRunner()

MARKER = "MARKER-9b7e1c44-file-text-must-not-leak"
QUESTION_WORD = "QUESTIONWORD3f8a"
QUESTION = f"where is my {QUESTION_WORD} budget"
TERM = "TERM6d2c"
NOTE = "NOTE-a51e-written-by-the-model"


@pytest.fixture
def notes(tmp_path: Path, config_file: Path) -> Path:
    root = make_tree(
        tmp_path / "allowed" / "Notes",
        {"household-budget.md": f"budget {TERM}\n{MARKER}", ".hidden.md": f"budget {MARKER}"},
    ).resolve()
    save_config(
        Config(schema_version=1, folders=(str(root),), model=ModelSettings(name=DEFAULT_MODEL)),
        config_file,
    )
    return root


def answering(
    monkeypatch: pytest.MonkeyPatch, models: list[dict[str, Any]] | None = None
) -> FakeOllama:
    """A fake Ollama whose model searches, reads the file it found and finishes with a note."""
    replies: list[ChatReply] = [
        call("search_text", terms=[TERM]),
        call("read_file", file_id="f1"),
        call("finish", file_ids=["f1"], note=NOTE),
    ]
    fake = FakeOllama(replies=replies) if models is None else FakeOllama(models, replies)
    return fake.install(monkeypatch)


def sent_to_ollama(fake: FakeOllama) -> str:
    """Every message text in every chat request."""
    return "\n".join(m["content"] for body in fake.chat_bodies for m in body["messages"])


def forms(path: Path) -> list[str]:
    """``path`` as it could appear in text or in JSON."""
    text = str(path)
    return [text, path.as_posix(), json.dumps(text)[1:-1]]


# --- --verbose --------------------------------------------------------------------------------


@pytest.mark.parametrize("extra", [[], ["--json"]])
def test_verbose_shows_no_question_terms_paths_contents_or_note(
    notes: Path, monkeypatch: pytest.MonkeyPatch, extra: list[str]
) -> None:
    answering(monkeypatch)
    result = runner.invoke(app, ["ask", QUESTION, "--verbose", *extra])
    assert result.exit_code == ExitCode.OK, result.stderr

    trace = result.stderr
    assert "search_text" in trace  # the trace is there...
    for secret in (QUESTION_WORD, TERM, MARKER, NOTE, "household-budget", *forms(notes)):
        assert secret not in trace  # ...but shows none of these


def test_json_stays_valid_with_verbose(notes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    answering(monkeypatch)
    result = runner.invoke(app, ["ask", QUESTION, "--verbose", "--json"])
    assert result.stdout.isascii()
    assert json.loads(result.stdout)["status"] == "ok"


# --- Nothing written to disk ------------------------------------------------------------------


@pytest.mark.parametrize("extra", [[], ["--model", "other:1b"]])
def test_ask_writes_nothing_and_never_saves_the_model_option(
    notes: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra: list[str]
) -> None:
    answering(monkeypatch, models=[installed(), installed("other:1b")])
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    result = runner.invoke(app, ["ask", QUESTION, *extra])
    assert result.exit_code == ExitCode.OK, result.stderr

    after = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert after == before  # no file created or changed, including the config


# --- Checks before any network use ------------------------------------------------------------


def test_no_approved_folders_sends_nothing(
    config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save_config(Config(schema_version=1, model=ModelSettings(name=DEFAULT_MODEL)), config_file)
    fake = answering(monkeypatch)
    result = runner.invoke(app, ["ask", QUESTION])
    assert result.exit_code == ExitCode.USAGE_OR_CONFIG
    assert fake.requests == []


def test_no_model_set_sends_nothing(
    notes: Path, config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save_config(Config(schema_version=1, folders=(str(notes),)), config_file)
    fake = answering(monkeypatch)
    result = runner.invoke(app, ["ask", QUESTION])
    assert result.exit_code == ExitCode.USAGE_OR_CONFIG
    assert fake.requests == []


def test_unsupported_platform_sends_nothing(notes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = answering(monkeypatch)
    monkeypatch.setattr("filedora.policy.paths.sys.platform", "darwin")
    result = runner.invoke(app, ["ask", QUESTION])
    assert result.exit_code == ExitCode.USAGE_OR_CONFIG
    assert fake.requests == []


@pytest.mark.parametrize("command", [["ask", QUESTION], ["model", "set", DEFAULT_MODEL]])
@pytest.mark.parametrize(
    "base_url", ["http://192.168.1.20:11434", "http://localhost:11434", "https://127.0.0.1:11434"]
)
def test_address_off_this_computer_is_refused_before_connecting(
    notes: Path,
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    command: list[str],
    base_url: str,
) -> None:
    save_config(
        Config(
            schema_version=1,
            folders=(str(notes),),
            model=ModelSettings(name=DEFAULT_MODEL, base_url=base_url),
        ),
        config_file,
    )
    before = config_file.read_bytes()
    fake = answering(monkeypatch)
    result = runner.invoke(app, command)
    assert result.exit_code == ExitCode.MODEL_UNAVAILABLE
    assert fake.requests == []
    assert config_file.read_bytes() == before


REFUSED = {
    "cloud": [installed("example:8b", remote=True)],
    "no tools": [installed("example:8b", capabilities=("completion",))],
    "not installed": [installed("something-else:2b")],
}


@pytest.mark.parametrize("models", REFUSED.values(), ids=REFUSED.keys())
def test_refused_model_never_gets_a_question(
    notes: Path, monkeypatch: pytest.MonkeyPatch, models: list[dict[str, object]]
) -> None:
    fake = answering(monkeypatch, models=models)
    result = runner.invoke(app, ["ask", QUESTION])
    assert result.exit_code == ExitCode.MODEL_UNAVAILABLE
    assert fake.chat_bodies == []


def test_model_option_is_checked_like_the_configured_model(
    notes: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = answering(monkeypatch, models=[installed(), installed("cloudy:70b", remote=True)])
    result = runner.invoke(app, ["ask", QUESTION, "--model", "cloudy:70b"])
    assert result.exit_code == ExitCode.MODEL_UNAVAILABLE
    assert fake.chat_bodies == []


@pytest.mark.parametrize("models", REFUSED.values(), ids=REFUSED.keys())
def test_model_set_never_saves_a_refused_model(
    notes: Path, config_file: Path, monkeypatch: pytest.MonkeyPatch, models: list[dict[str, object]]
) -> None:
    FakeOllama(models=models).install(monkeypatch)
    before = config_file.read_bytes()
    result = runner.invoke(app, ["model", "set", "example:8b"])
    assert result.exit_code == ExitCode.MODEL_UNAVAILABLE
    assert config_file.read_bytes() == before


# --- What is shown and what is sent -----------------------------------------------------------


def test_text_from_files_and_the_model_is_sanitized(
    notes: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (notes / "re‮port.md").write_text("budget \x1b[31mred\x07", encoding="utf-8")
    FakeOllama(
        replies=[
            call("search_text", terms=["red"]),
            call("finish", file_ids=["f1"], note="done \x1b]0;title\x07 ‮evil"),
        ]
    ).install(monkeypatch)
    result = runner.invoke(app, ["ask", QUESTION])
    assert result.exit_code == ExitCode.OK, result.stderr
    for unsafe in ("\x1b", "\x07", "‮"):
        assert unsafe not in result.stdout
        assert unsafe not in result.stderr


def raw_reply(message: dict[str, Any]) -> httpx.Response:
    """A chat reply written with json.dumps, which escapes lone surrogates as a server could."""
    body = {"model": DEFAULT_MODEL, "message": {"role": "assistant", **message}, "done": True}
    return httpx.Response(200, content=json.dumps(body).encode("ascii"))


def test_lone_surrogates_never_crash_ask(notes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Lone surrogates from the model, or in a question typed with invalid bytes on Linux,
    # cannot be encoded as UTF-8. Before, the next request to Ollama crashed with a traceback.
    lone = chr(0xDCFF)
    fake = FakeOllama(
        replies=[
            raw_reply({**call("search_text", terms=[TERM]), "content": "thinking " + lone}),
            raw_reply(call("finish", file_ids=["f1"], note="done " + lone)),
        ]
    ).install(monkeypatch)
    result = runner.invoke(app, ["ask", QUESTION + lone])
    assert result.exit_code == ExitCode.OK, result.stderr
    assert "household-budget.md" in result.stdout
    chat_requests = [r for r in fake.requests if r.url.path == "/api/chat"]
    assert len(chat_requests) == 2
    for request in chat_requests:
        request.content.decode("utf-8")  # valid UTF-8 on the wire
    for stream in (result.stdout, result.stderr):
        assert lone not in stream


def test_error_messages_are_sanitized(notes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    answering(monkeypatch)
    result = runner.invoke(app, ["ask", QUESTION, "--model", "\x1b[2Jwipe"])
    assert result.exit_code == ExitCode.MODEL_UNAVAILABLE
    assert "\x1b" not in result.stderr
    assert "\\u001b" in result.stderr


def test_ollama_never_sees_where_the_folder_is(
    notes: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = answering(monkeypatch)
    assert runner.invoke(app, ["ask", QUESTION]).exit_code == ExitCode.OK

    sent = sent_to_ollama(fake)
    assert "household-budget.md" in sent  # the file was shown, by its relative path...
    for form in forms(notes):
        assert form not in sent  # ...never by where it is
    assert MARKER in sent  # read_file sent the file text (allowed) ...
    assert ".hidden" not in sent  # ... but never a file the policy skips
