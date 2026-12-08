"""The ``filedora doctor`` command: every check is reported, and the exit code says what failed.

Each report line is ``STATUS AREA MESSAGE``: status is ok, warn, fail or skip; area is config,
folder, ollama, model or cloud. Ollama is replaced by :class:`tests.fake_ollama.FakeOllama`.
"""

from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from filedora.cli.app import app
from filedora.cli.exit_codes import ExitCode
from filedora.config import Config, ModelSettings, save_config
from filedora.policy import access
from filedora.policy.paths import UnsupportedPlatformError
from tests.fake_ollama import CLOUD_ON, DEFAULT_MODEL, FakeOllama, installed
from tests.fixtures import make_tree

runner = CliRunner()


@pytest.fixture
def notes(tmp_path: Path) -> Path:
    return make_tree(tmp_path / "allowed" / "Notes", {"a.md": "text"}).resolve()


def configure(
    config_file: Path,
    folders: tuple[str, ...],
    *,
    model: str = DEFAULT_MODEL,
    base_url: str = "http://127.0.0.1:11434",
) -> None:
    settings = ModelSettings(name=model, base_url=base_url)
    save_config(Config(schema_version=1, folders=folders, model=settings), config_file)


def doctor(code: ExitCode) -> list[tuple[str, str, str]]:
    """Run ``doctor``, check its exit code and return the report lines (without the summary)."""
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == code, result.stdout + result.stderr
    *checks, summary = result.stdout.splitlines()
    rows = []
    for line in checks:
        status, area, message = line.split(maxsplit=2)
        rows.append((status, area, message))
    assert summary == summary_for(rows)
    return rows


def summary_for(rows: list[tuple[str, str, str]]) -> str:
    fails = sum(status == "fail" for status, _, _ in rows)
    warns = sum(status == "warn" for status, _, _ in rows)
    if fails:
        return f"Problems found: {fails}. See the lines marked fail."
    if warns:
        return f"No problems found. Warnings: {warns}."
    return "All checks passed."


def only(rows: list[tuple[str, str, str]], area: str) -> tuple[str, str]:
    found = [(status, message) for status, row_area, message in rows if row_area == area]
    assert len(found) == 1, rows
    return found[0]


def paths(fake: FakeOllama) -> list[tuple[str, str]]:
    return [(r.method, r.url.path) for r in fake.requests]


# --- Everything works -------------------------------------------------------------------------


def test_all_checks_pass(notes: Path, config_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    configure(config_file, (str(notes),))
    fake = FakeOllama().install(monkeypatch)
    rows = doctor(ExitCode.OK)

    assert [(status, area) for status, area, _ in rows] == [
        ("ok", "config"),
        ("ok", "folder"),
        ("ok", "ollama"),
        ("ok", "model"),
        ("ok", "cloud"),
    ]
    assert str(config_file) in only(rows, "config")[1]
    assert only(rows, "folder")[1] == str(notes)
    assert "0.40.21" in only(rows, "ollama")[1]
    assert "http://127.0.0.1:11434" in only(rows, "ollama")[1]
    assert DEFAULT_MODEL in only(rows, "model")[1]
    assert "tool calling" in only(rows, "model")[1]
    assert "turned off" in only(rows, "cloud")[1]
    assert paths(fake) == [
        ("GET", "/api/version"),
        ("GET", "/api/tags"),
        ("POST", "/api/show"),
        ("GET", "/api/status"),
    ]


def test_each_folder_gets_a_line(
    tmp_path: Path, notes: Path, config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = make_tree(tmp_path / "allowed" / "Other", {"b.md": "text"}).resolve()
    configure(config_file, (str(notes), str(other)))
    FakeOllama().install(monkeypatch)
    rows = doctor(ExitCode.OK)
    assert [(s, m) for s, a, m in rows if a == "folder"] == [("ok", str(notes)), ("ok", str(other))]


# --- Config and folders (exit 2) --------------------------------------------------------------


def test_no_config_file_reports_what_to_set_up(
    config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeOllama().install(monkeypatch)
    rows = doctor(ExitCode.USAGE_OR_CONFIG)

    config_lines = [(s, m) for s, a, m in rows if a == "config"]
    assert config_lines[0][0] == "ok"
    assert "No config file yet" in config_lines[0][1]
    assert ("fail", "No model is set. Choose one with: filedora model set NAME") in config_lines
    status, message = only(rows, "folder")
    assert status == "fail"
    assert "filedora folders add PATH" in message
    # Ollama is still checked at the default address.
    assert only(rows, "ollama")[0] == "ok"
    assert only(rows, "model") == ("skip", "Not checked: no model is set.")
    assert only(rows, "cloud")[0] == "ok"
    assert ("GET", "/api/tags") not in paths(fake)
    assert not config_file.exists()


def test_broken_config_stops_before_anything_else(
    config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_file.parent.mkdir(parents=True, exist_ok=True)
    config_file.write_text("schema_version = 99\n", encoding="utf-8")
    fake = FakeOllama().install(monkeypatch)
    rows = doctor(ExitCode.USAGE_OR_CONFIG)

    status, message = only(rows, "config")
    assert status == "fail"
    assert "schema_version" in message
    assert [area for _, area, _ in rows if area != "config"] == []
    assert fake.requests == []


def test_a_missing_folder_fails_and_the_rest_is_still_checked(
    tmp_path: Path, notes: Path, config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gone = tmp_path / "allowed" / "Gone"
    configure(config_file, (str(gone), str(notes)))
    FakeOllama().install(monkeypatch)
    rows = doctor(ExitCode.USAGE_OR_CONFIG)

    assert [(s, m) for s, a, m in rows if a == "folder"] == [
        ("fail", f"{gone}: not available (not found)"),
        ("ok", str(notes)),
    ]
    assert only(rows, "ollama")[0] == "ok"
    assert only(rows, "model")[0] == "ok"
    assert only(rows, "cloud")[0] == "ok"


def test_unsupported_platform_is_a_folder_failure(
    notes: Path, config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(config_file, (str(notes),))
    FakeOllama().install(monkeypatch)

    def unsupported() -> None:
        raise UnsupportedPlatformError("FileDora's file policy does not support this system")

    monkeypatch.setattr(access, "require_supported_platform", unsupported)
    rows = doctor(ExitCode.USAGE_OR_CONFIG)
    assert only(rows, "folder") == ("fail", "FileDora's file policy does not support this system")
    assert only(rows, "model")[0] == "ok"


def test_config_and_model_failures_together_exit_2(
    tmp_path: Path, config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(config_file, (str(tmp_path / "Gone"),), model="missing:1b")
    FakeOllama().install(monkeypatch)
    rows = doctor(ExitCode.USAGE_OR_CONFIG)
    assert only(rows, "folder")[0] == "fail"
    assert only(rows, "model")[0] == "fail"


# --- Ollama and the model (exit 3) ------------------------------------------------------------


def test_ollama_not_running(
    notes: Path, config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(config_file, (str(notes),))
    FakeOllama(unreachable=True).install(monkeypatch)
    rows = doctor(ExitCode.MODEL_UNAVAILABLE)

    assert only(rows, "folder")[0] == "ok"
    status, message = only(rows, "ollama")
    assert status == "fail"
    assert "Could not reach Ollama" in message
    assert only(rows, "model") == ("skip", "Not checked: Ollama is not available.")
    assert only(rows, "cloud") == ("skip", "Not checked: Ollama is not available.")


def test_ollama_timeout(notes: Path, config_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    configure(config_file, (str(notes),))
    FakeOllama(version=httpx.ReadTimeout("slow")).install(monkeypatch)
    rows = doctor(ExitCode.MODEL_UNAVAILABLE)
    assert only(rows, "ollama") == ("fail", "Ollama did not answer in time.")


def test_refused_address_sends_nothing(
    notes: Path, config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(config_file, (str(notes),), base_url="http://localhost:11434")
    fake = FakeOllama().install(monkeypatch)
    rows = doctor(ExitCode.MODEL_UNAVAILABLE)
    assert only(rows, "ollama") == (
        "fail",
        "Use 127.0.0.1 instead of localhost in the Ollama address.",
    )
    assert only(rows, "model")[0] == "skip"
    assert fake.requests == []


@pytest.mark.parametrize(
    ("models", "expected"),
    [
        ([], "is not installed in Ollama. Install it with: ollama pull"),
        ([installed(remote=True)], "runs on a remote server"),
        ([installed(capabilities=("completion",))], "does not support tool calling"),
    ],
)
def test_model_problems(
    notes: Path,
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    models: list[dict[str, Any]],
    expected: str,
) -> None:
    configure(config_file, (str(notes),))
    fake = FakeOllama(models=models).install(monkeypatch)
    rows = doctor(ExitCode.MODEL_UNAVAILABLE)

    status, message = only(rows, "model")
    assert status == "fail"
    assert expected in message
    assert only(rows, "cloud")[0] == "ok"
    assert fake.chat_bodies == []


# --- The cloud setting (advice only) ----------------------------------------------------------


def test_cloud_features_on_is_a_warning(
    notes: Path, config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(config_file, (str(notes),))
    FakeOllama(status=CLOUD_ON).install(monkeypatch)
    rows = doctor(ExitCode.OK)
    status, message = only(rows, "cloud")
    assert status == "warn"
    assert "OLLAMA_NO_CLOUD=1" in message


@pytest.mark.parametrize(
    "status",
    [
        httpx.Response(404, text="404 page not found"),
        httpx.Response(200, json={"something": "else"}),
        httpx.Response(200, content=b"not json"),
    ],
)
def test_unknown_cloud_setting_is_a_warning(
    notes: Path, config_file: Path, monkeypatch: pytest.MonkeyPatch, status: httpx.Response
) -> None:
    configure(config_file, (str(notes),))
    FakeOllama(status=status).install(monkeypatch)
    rows = doctor(ExitCode.OK)
    assert only(rows, "cloud") == (
        "warn",
        "Could not read Ollama's cloud setting. This Ollama may be too old to report it.",
    )


# --- Shown safely -----------------------------------------------------------------------------


def test_text_from_ollama_is_sanitized(
    notes: Path, config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(config_file, (str(notes),))
    FakeOllama(version="0.1\x1b[2J\u202e").install(monkeypatch)
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == ExitCode.OK
    assert "\x1b" not in result.stdout
    assert "\u202e" not in result.stdout
    assert "0.1\\u001b[2J\\u202e" in result.stdout
