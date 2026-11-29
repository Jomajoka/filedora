"""Test isolation that applies to every test.

Each test gets its own config folder and a fake home folder inside pytest's ``tmp_path``, so no
test can read or change the real FileDora config or treat the real home folder as special.
"""

from pathlib import Path

import pytest

from filedora.config import CONFIG_DIR_ENV


@pytest.fixture(autouse=True)
def isolated_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config_dir = tmp_path / "config"
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv(CONFIG_DIR_ENV, str(config_dir))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))


@pytest.fixture
def config_file(tmp_path: Path) -> Path:
    return tmp_path / "config" / "config.toml"


@pytest.fixture
def home(tmp_path: Path) -> Path:
    return tmp_path / "home"
