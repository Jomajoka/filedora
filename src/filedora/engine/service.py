"""The engine's entry points for the CLI (and any future front end).

Functions here return typed results and raise typed errors. They never print or prompt.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from filedora.clock import Clock, SystemClock
from filedora.config import Config, load_config, save_config
from filedora.engine.agent import run_agent
from filedora.engine.limits import RUN_TIMEOUT_SECONDS, TOOL_LIMITS
from filedora.models.ollama import LocalModel, OllamaClient
from filedora.policy.access import FilePolicy, UnavailableFolder
from filedora.policy.folders import matches_approved, validate_folder
from filedora.policy.paths import same_path
from filedora.tools.baseline import keyword_search
from filedora.tools.context import ToolContext, ToolLimits
from filedora.tools.query import query_words
from filedora.types import AgentResult, SearchResponse, TraceEvent


class FolderNotApproved(Exception):
    """The folder to remove is not in the approved list."""


class NoApprovedFolders(Exception):
    """There is nothing to search until the user approves a folder."""


class NoSearchWords(Exception):
    """The query has no words left once stop words are dropped."""


class EmptyInput(Exception):
    """The question or the model name is empty."""


class NoModelSet(Exception):
    """No model is configured, and none was given for this run."""


@dataclass(frozen=True)
class SearchResult:
    words: tuple[str, ...]
    response: SearchResponse
    unavailable: tuple[UnavailableFolder, ...]
    """Approved folders that could not be searched, and why."""


@dataclass(frozen=True)
class AskResult:
    result: AgentResult
    model: LocalModel
    """The model that answered, as Ollama lists it."""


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


def ask(
    question: str,
    config_file: Path | None = None,
    *,
    model: str | None = None,
    clock: Clock | None = None,
    on_trace: Callable[[TraceEvent], None] | None = None,
) -> AskResult:
    """Let the model answer ``question`` from the approved folders.

    ``model`` replaces the configured model for this run only; it is never saved. Everything
    that can be checked without the network (question, config, folders, model name, platform,
    Ollama address) is checked before any request is sent.

    Raises :class:`EmptyInput`, :class:`NoApprovedFolders`, :class:`NoModelSet`, a config
    error, ``UnsupportedPlatformError``, or ``ModelError`` (including ``ModelRefused``) when
    Ollama or the model cannot be used. Problems during the run are reported in the result.
    """
    question = question.strip()
    if not question:
        raise EmptyInput("the question is empty")
    config = load_config(config_file)
    if not config.folders:
        raise NoApprovedFolders("no approved folders")
    if model is not None and not model.strip():
        raise EmptyInput("the model name is empty")
    name = (model if model is not None else config.model.name).strip()
    if not name:
        raise NoModelSet("no model is set")
    policy = FilePolicy(config.folders, monotonic=time.monotonic)
    with OllamaClient(config.model.base_url) as client:
        local = client.check_model(name)
        client.model = local.name
        result = run_agent(
            question,
            model=client,
            policy=policy,
            clock=clock or SystemClock(),
            monotonic=time.monotonic,
            on_trace=on_trace,
        )
    return AskResult(result=result, model=local)


def set_model(name: str, config_file: Path | None = None) -> LocalModel:
    """Check ``name`` with Ollama and save it as the model to use.

    The config is changed only if the model passes the same checks ``ask`` makes. Raises
    :class:`EmptyInput`, a config error, or ``ModelError`` (including ``ModelRefused``).
    """
    name = name.strip()
    if not name:
        raise EmptyInput("the model name is empty")
    config = load_config(config_file)
    with OllamaClient(config.model.base_url) as client:
        local = client.check_model(name)
    updated = Config(
        schema_version=config.schema_version,
        folders=config.folders,
        model=config.model.model_copy(update={"name": local.name}),
    )
    save_config(updated, config_file)
    return local
