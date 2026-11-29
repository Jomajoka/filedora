"""The engine's entry points for the CLI (and any future front end).

Functions here return typed results and raise typed errors. They never print or prompt.
"""

from dataclasses import dataclass
from pathlib import Path

from filedora.config import Config, load_config, save_config
from filedora.policy.folders import matches_approved, validate_folder
from filedora.policy.paths import same_path


class FolderNotApproved(Exception):
    """The folder to remove is not in the approved list."""


@dataclass(frozen=True)
class AddFolderResult:
    folder: str
    already_approved: bool


def list_folders(config_file: Path | None = None) -> tuple[str, ...]:
    return load_config(config_file).folders


def add_folder(raw: str, config_file: Path | None = None) -> AddFolderResult:
    """Validate a folder and add its real path to the approved list.

    Overlapping folders are allowed; searches remove duplicates.
    """
    config = load_config(config_file)
    folder = validate_folder(raw)
    for existing in config.folders:
        if same_path(Path(existing), folder):
            return AddFolderResult(folder=existing, already_approved=True)
    updated = Config(
        schema_version=config.schema_version,
        folders=(*config.folders, str(folder)),
        model=config.model,
    )
    save_config(updated, config_file)
    return AddFolderResult(folder=str(folder), already_approved=False)


def remove_folder(raw: str, config_file: Path | None = None) -> str:
    """Revoke an approved folder, even if it no longer exists. Returns the removed entry."""
    config = load_config(config_file)
    for existing in config.folders:
        if matches_approved(raw, existing):
            remaining = tuple(f for f in config.folders if f != existing)
            updated = Config(
                schema_version=config.schema_version, folders=remaining, model=config.model
            )
            save_config(updated, config_file)
            return existing
    raise FolderNotApproved("that folder is not approved")
