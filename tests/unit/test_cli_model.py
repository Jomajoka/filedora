"""The ``filedora model set NAME`` command."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from filedora.cli.app import app
from filedora.cli.exit_codes import ExitCode
from filedora.config import Config, ModelSettings, load_config, save_config
from tests.fake_ollama import FakeOllama, installed

runner = CliRunner()

FOLDER = str(Path(__file__).resolve().parent)
"""Any absolute path: ``model set`` never touches the folders."""


@pytest.fixture
def config(config_file: Path) -> Config:
    saved = Config(
        schema_version=1,
        folders=(FOLDER,),
        model=ModelSettings(name="old:1b", base_url="http://127.0.0.1:11500"),
    )
    save_config(saved, config_file)
    return saved


def test_saves_the_checked_name_and_keeps_everything_else(
    config: Config, config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeOllama(models=[installed("example:latest")]).install(monkeypatch)
    result = runner.invoke(app, ["model", "set", "example"])
    assert result.exit_code == ExitCode.OK, result.stderr
    assert result.stdout == "Model set: example:latest\n"

    saved = load_config(config_file)
    assert saved.model.name == "example:latest"
    assert saved.model.base_url == config.model.base_url
    assert saved.folders == config.folders
    assert {request.url.port for request in fake.requests} == {11500}
    assert fake.chat_bodies == []


def test_works_with_no_config_file(config_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    FakeOllama().install(monkeypatch)
    result = runner.invoke(app, ["model", "set", "example:8b"])
    assert result.exit_code == ExitCode.OK, result.stderr
    assert load_config(config_file).model.name == "example:8b"
    assert load_config(config_file).folders == ()


@pytest.mark.parametrize("name", ["", "  "])
def test_empty_name_exits_2(
    config: Config, config_file: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    fake = FakeOllama().install(monkeypatch)
    before = config_file.read_bytes()
    result = runner.invoke(app, ["model", "set", name])
    assert result.exit_code == ExitCode.USAGE_OR_CONFIG
    assert fake.requests == []
    assert config_file.read_bytes() == before


def test_ollama_not_running_exits_3_and_changes_nothing(
    config: Config, config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    FakeOllama(unreachable=True).install(monkeypatch)
    before = config_file.read_bytes()
    result = runner.invoke(app, ["model", "set", "example:8b"])
    assert result.exit_code == ExitCode.MODEL_UNAVAILABLE
    assert "Could not reach Ollama" in result.stderr
    assert config_file.read_bytes() == before


def test_refusal_says_why(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    FakeOllama(models=[installed(capabilities=("completion",))]).install(monkeypatch)
    result = runner.invoke(app, ["model", "set", "example:8b"])
    assert result.exit_code == ExitCode.MODEL_UNAVAILABLE
    assert "does not support tool calling" in result.stderr


def test_broken_config_exits_2(config_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config_file.parent.mkdir(parents=True, exist_ok=True)
    config_file.write_text("schema_version = 99\n", encoding="utf-8")
    fake = FakeOllama().install(monkeypatch)
    result = runner.invoke(app, ["model", "set", "example:8b"])
    assert result.exit_code == ExitCode.USAGE_OR_CONFIG
    assert fake.requests == []
