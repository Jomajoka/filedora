"""Loading and saving the FileDora config file.

The config is a TOML file in the per-user config folder. It stores settings only: never
questions, search terms or file contents. A missing file means no approved folders. An invalid
file or an unknown schema version stops the program; it never falls back to broader access.
"""

import os
import tempfile
import tomllib
from contextlib import suppress
from pathlib import Path
from typing import Literal

import platformdirs
import tomli_w
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

SCHEMA_VERSION: Literal[1] = 1
CONFIG_DIR_ENV = "FILEDORA_CONFIG_DIR"
CONFIG_FILE_NAME = "config.toml"
DEFAULT_BASE_URL = "http://127.0.0.1:11434"
_MAX_CONFIG_BYTES = 1024 * 1024


class ConfigError(Exception):
    """The config file is missing a required setting, malformed, or from an unknown version."""


class ModelSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    name: str = ""
    base_url: str = DEFAULT_BASE_URL


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1]
    folders: tuple[str, ...] = ()
    model: ModelSettings = ModelSettings()

    @field_validator("folders")
    @classmethod
    def _folders_are_absolute(cls, folders: tuple[str, ...]) -> tuple[str, ...]:
        for folder in folders:
            if not folder or not Path(folder).is_absolute():
                raise ValueError(f"folder entries must be absolute paths, got {folder!r}")
        return folders


def empty_config() -> Config:
    return Config(schema_version=SCHEMA_VERSION)


def config_dir() -> Path:
    """The folder holding the config file.

    ``FILEDORA_CONFIG_DIR`` overrides the platform default. It only changes where settings are
    stored, never what may be searched.
    """
    override = os.environ.get(CONFIG_DIR_ENV)
    if override is not None:
        path = Path(override)
        if not path.is_absolute():
            raise ConfigError(f"{CONFIG_DIR_ENV} must be an absolute path")
        return path
    return platformdirs.user_config_path("filedora", appauthor=False, roaming=True)


def config_path() -> Path:
    return config_dir() / CONFIG_FILE_NAME


def load_config(path: Path | None = None) -> Config:
    path = path if path is not None else config_path()
    try:
        with path.open("rb") as f:
            data = f.read(_MAX_CONFIG_BYTES + 1)
    except FileNotFoundError:
        return empty_config()
    except OSError as e:
        raise ConfigError(f"cannot read the config file at {path}: {e.strerror}") from None
    if len(data) > _MAX_CONFIG_BYTES:
        raise ConfigError(f"the config file at {path} is too large")

    try:
        raw = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"the config file at {path} is not valid TOML: {e}") from None

    version = raw.get("schema_version")
    if version != SCHEMA_VERSION:
        raise ConfigError(
            f"the config file at {path} has schema_version {version!r}; "
            f"this version of FileDora only understands {SCHEMA_VERSION}"
        )
    try:
        return Config.model_validate(raw)
    except ValidationError as e:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors()
        )
        raise ConfigError(f"the config file at {path} is invalid: {problems}") from None


def save_config(config: Config, path: Path | None = None) -> None:
    """Write the config atomically: a crash never leaves a half-written file."""
    path = path if path is not None else config_path()
    text = tomli_w.dumps(config.model_dump(mode="json"))
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".config-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        with suppress(FileNotFoundError):
            os.unlink(tmp_name)
        raise
