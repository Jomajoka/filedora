"""``filedora doctor``: what it reads, sends, changes and accepts.

Safety tests: never weaken, skip or delete them.

- ``doctor`` reads no file contents and changes nothing: not the config, not the folders.
- What reaches Ollama never contains where the approved folders are, and no chat request is sent.
- An address that is not a literal loopback IP is refused before any request.
- A cloud model is reported as a failure, never as ok, whatever Ollama's cloud setting says.
"""

from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from filedora.cli.app import app
from filedora.cli.exit_codes import ExitCode
from filedora.config import Config, ModelSettings, save_config
from filedora.policy.access import FilePolicy
from tests.fake_ollama import CLOUD_OFF, CLOUD_ON, DEFAULT_MODEL, FakeOllama, installed
from tests.fixtures import make_tree

runner = CliRunner()

MARKER = "MARKER-4e2a90c1-file-text-must-not-leak"
FOLDER_NAME = "FolderName7c13"


@pytest.fixture
def notes(tmp_path: Path, config_file: Path) -> Path:
    root = make_tree(
        tmp_path / "allowed" / FOLDER_NAME, {"budget.md": MARKER, "sub/deeper.txt": MARKER}
    ).resolve()
    save_config(
        Config(schema_version=1, folders=(str(root),), model=ModelSettings(name=DEFAULT_MODEL)),
        config_file,
    )
    return root


def snapshot(folder: Path) -> dict[str, tuple[int, bytes]]:
    return {
        str(p.relative_to(folder)): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else b"")
        for p in sorted(folder.rglob("*"))
    }


def test_doctor_reads_no_files_and_changes_nothing(
    notes: Path, config_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("doctor must not scan or read files")

    monkeypatch.setattr(FilePolicy, "scan", forbidden)
    monkeypatch.setattr(FilePolicy, "read_text", forbidden)
    FakeOllama().install(monkeypatch)
    config_before = config_file.read_bytes()
    config_dir_before = sorted(p.name for p in config_file.parent.iterdir())
    folder_before = snapshot(notes)

    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == ExitCode.OK, result.stdout + result.stderr
    assert MARKER not in result.stdout + result.stderr
    assert config_file.read_bytes() == config_before
    assert sorted(p.name for p in config_file.parent.iterdir()) == config_dir_before
    assert snapshot(notes) == folder_before


def test_nothing_about_the_folders_reaches_ollama(
    notes: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeOllama().install(monkeypatch)
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == ExitCode.OK, result.stdout + result.stderr

    assert fake.requests
    assert fake.chat_bodies == []
    for request in fake.requests:
        sent = str(request.url) + request.content.decode("utf-8")
        for secret in (MARKER, FOLDER_NAME, str(notes), notes.as_posix()):
            assert secret not in sent
        assert request.url.host == "127.0.0.1"


@pytest.mark.parametrize(
    "base_url",
    [
        "http://localhost:11434",
        "http://192.168.1.20:11434",
        "http://ollama.example:11434",
        "https://127.0.0.1:11434",
        "http://127.0.0.1",
    ],
)
def test_a_refused_address_gets_no_request(
    notes: Path, config_file: Path, monkeypatch: pytest.MonkeyPatch, base_url: str
) -> None:
    save_config(
        Config(
            schema_version=1,
            folders=(str(notes),),
            model=ModelSettings(name=DEFAULT_MODEL, base_url=base_url),
        ),
        config_file,
    )
    fake = FakeOllama().install(monkeypatch)
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == ExitCode.MODEL_UNAVAILABLE
    assert fake.requests == []
    for line in result.stdout.splitlines():
        if line.split()[1:2] in (["ollama"], ["model"], ["cloud"]):
            assert not line.startswith("ok "), line


@pytest.mark.parametrize("status", [CLOUD_OFF, CLOUD_ON])
def test_a_cloud_model_always_fails(
    notes: Path, monkeypatch: pytest.MonkeyPatch, status: dict[str, Any]
) -> None:
    FakeOllama(models=[installed(remote=True)], status=status).install(monkeypatch)
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == ExitCode.MODEL_UNAVAILABLE
    model_lines = [line for line in result.stdout.splitlines() if line.split()[1:2] == ["model"]]
    assert len(model_lines) == 1
    assert model_lines[0].startswith("fail ")
