"""The engine's entry points for the CLI (and any future front end).

Functions here return typed results and raise typed errors. They never print or prompt.
"""

import time
from dataclasses import dataclass
from pathlib import Path

from filedora.clock import Clock, SystemClock
from filedora.config import Config, load_config, save_config
from filedora.engine.limits import RUN_TIMEOUT_SECONDS, TOOL_LIMITS
from filedora.policy.access import FilePolicy, UnavailableFolder
from filedora.policy.folders import matches_approved, validate_folder
from filedora.policy.paths import same_path
from filedora.tools.baseline import keyword_search
from filedora.tools.context import ToolContext, ToolLimits
from filedora.tools.query import query_words
from filedora.types import SearchResponse


class FolderNotApproved(Exception):
    """The folder to remove is not in the approved list."""


class NoApprovedFolders(Exception):
    """There is nothing to search until the user approves a folder."""


class NoSearchWords(Exception):
    """The query has no words left once stop words are dropped."""


@dataclass(frozen=True)
class SearchResult:
    words: tuple[str, ...]
    response: SearchResponse
    unavailable: tuple[UnavailableFolder, ...]
    """Approved folders that could not be searched, and why."""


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


def search(
    query: str,
    config_file: Path | None = None,
    *,
    clock: Clock | None = None,
    limits: ToolLimits = TOOL_LIMITS,
) -> SearchResult:
    """Keyword search of the approved folders, with no model.

    Raises :class:`NoApprovedFolders`, :class:`NoSearchWords`, a config error, or
    ``UnsupportedPlatformError`` on systems where the file policy is not implemented.
    """
    words = query_words(query)
    if not words:
        raise NoSearchWords("the query has no search words (only common words like 'the')")
    config = load_config(config_file)
    if not config.folders:
        raise NoApprovedFolders("no approved folders")
    policy = FilePolicy(config.folders, monotonic=time.monotonic)
    ctx = ToolContext(
        policy=policy,
        clock=clock or SystemClock(),
        limits=limits,
        deadline=time.monotonic() + RUN_TIMEOUT_SECONDS,
        monotonic=time.monotonic,
    )
    return SearchResult(
        words=tuple(words),
        response=keyword_search(ctx, words),
        unavailable=policy.unavailable,
    )
