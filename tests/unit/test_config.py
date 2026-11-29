"""Config loading and saving."""

from pathlib import Path

import pytest

from filedora.config import (
    CONFIG_DIR_ENV,
    Config,
    ConfigError,
    ModelSettings,
    config_path,
    empty_config,
    load_config,
    save_config,
)


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_missing_file_means_no_folders(config_file: Path) -> None:
    config = load_config(config_file)
    assert config.folders == ()
    assert config.schema_version == 1
    assert not config_file.exists()


def test_round_trip(config_file: Path, tmp_path: Path) -> None:
    folder = str(tmp_path / "Notes")
    original = Config(schema_version=1, folders=(folder,), model=ModelSettings(name="some-model"))
    save_config(original, config_file)
    assert load_config(config_file) == original


def test_saved_file_matches_documented_format(config_file: Path, tmp_path: Path) -> None:
    save_config(Config(schema_version=1, folders=(str(tmp_path / "Notes"),)), config_file)
    text = config_file.read_text(encoding="utf-8")
    assert text.startswith("schema_version = 1\n")
    assert "[model]" in text
    assert 'base_url = "http://127.0.0.1:11434"' in text


def test_save_replaces_existing_file_and_leaves_no_temp_files(config_file: Path) -> None:
    save_config(empty_config(), config_file)
    save_config(Config(schema_version=1, folders=(str(config_file.parent),)), config_file)
    assert [p.name for p in config_file.parent.iterdir()] == ["config.toml"]


def test_failed_save_keeps_old_file(config_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    save_config(empty_config(), config_file)
    before = config_file.read_bytes()

    def broken_replace(src: str, dst: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("filedora.config.os.replace", broken_replace)
    with pytest.raises(OSError):
        save_config(Config(schema_version=1, folders=(str(config_file.parent),)), config_file)
    assert config_file.read_bytes() == before
    assert [p.name for p in config_file.parent.iterdir()] == ["config.toml"]


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("schema_version = ", "not valid TOML"),
        ("folders = []\n", "schema_version None"),
        ("schema_version = 2\n", "schema_version 2"),
        ('schema_version = "1"\n', "schema_version '1'"),
        ("schema_version = 1\nunknown = true\n", "invalid"),
        ('schema_version = 1\nfolders = ["relative/path"]\n', "absolute"),
        ('schema_version = 1\nfolders = [""]\n', "absolute"),
        ("schema_version = 1\nfolders = [1]\n", "invalid"),
        ('schema_version = 1\nfolders = "not-a-list"\n', "invalid"),
        ("schema_version = 1\n[model]\nname = 3\n", "invalid"),
        ("schema_version = 1\n[model]\nextra = 1\n", "invalid"),
    ],
)
def test_invalid_config_is_an_error(config_file: Path, text: str, fragment: str) -> None:
    write(config_file, text)
    with pytest.raises(ConfigError, match=fragment):
        load_config(config_file)


def test_invalid_utf8_is_an_error(config_file: Path) -> None:
    config_file.parent.mkdir(parents=True)
    config_file.write_bytes(b"schema_version = 1\n# \xff\n")
    with pytest.raises(ConfigError, match="not valid TOML"):
        load_config(config_file)


def test_huge_file_is_an_error(config_file: Path) -> None:
    write(config_file, "schema_version = 1\n" + "#" * (1024 * 1024 + 1))
    with pytest.raises(ConfigError, match="too large"):
        load_config(config_file)


def test_config_dir_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(CONFIG_DIR_ENV, str(tmp_path / "elsewhere"))
    assert config_path() == tmp_path / "elsewhere" / "config.toml"


def test_relative_config_dir_override_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(CONFIG_DIR_ENV, "relative")
    with pytest.raises(ConfigError, match="absolute"):
        config_path()


def test_tests_never_use_the_real_config_dir(tmp_path: Path) -> None:
    assert tmp_path in config_path().parents
