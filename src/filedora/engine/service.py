"""The engine's entry points for the CLI (and any future front end).

Functions here return typed results and raise typed errors. They never print or prompt.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from filedora.clock import Clock, SystemClock
from filedora.config import Config, ConfigError, config_path, load_config, save_config
from filedora.engine.agent import run_agent
from filedora.engine.limits import RUN_TIMEOUT_SECONDS, TOOL_LIMITS
from filedora.models.base import ModelError
from filedora.models.ollama import LocalModel, OllamaClient
from filedora.policy.access import FilePolicy, UnavailableFolder
from filedora.policy.folders import matches_approved, validate_folder
from filedora.policy.paths import UnsupportedPlatformError, same_path
from filedora.tools.baseline import keyword_search
from filedora.tools.context import ToolContext, ToolLimits
from filedora.tools.dates import DateQuery, parse_dates
from filedora.tools.query import query_words, type_hints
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
    dates: DateQuery
    """The date phrases understood in the query, and their range (``dates.dates``)."""
    response: SearchResponse
    unavailable: tuple[UnavailableFolder, ...]
    """Approved folders that could not be searched, and why."""


@dataclass(frozen=True)
class AskResult:
    result: AgentResult
    model: LocalModel
    """The model that answered, as Ollama lists it."""


class CheckArea(StrEnum):
    CONFIG = "config"
    FOLDER = "folder"
    OLLAMA = "ollama"
    MODEL = "model"
    CLOUD = "cloud"


class CheckStatus(StrEnum):
    OK = "ok"
    WARN = "warn"
    """Worth knowing, but nothing stops FileDora from working."""
    FAIL = "fail"
    SKIP = "skip"
    """Not checked, because something it needs failed first."""


@dataclass(frozen=True)
class Check:
    """One line of the ``doctor`` report."""

    area: CheckArea
    status: CheckStatus
    message: str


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

    Date phrases such as "last month" become a date range (see ``tools/dates.py``): files
    modified in it come first. Words naming a kind of file ("pdf", "photos") put files of that
    kind next (see ``tools/query.py``). Raises :class:`NoApprovedFolders`, :class:`NoSearchWords`, a
    config error, or ``UnsupportedPlatformError`` on systems where the file policy is not
    implemented.
    """
    clock = clock or SystemClock()
    dates = parse_dates(query, clock.now().date())
    words = query_words(dates.text)
    if not words and dates.dates is None:
        raise NoSearchWords("the query has no search words (only common words like 'the')")
    config = load_config(config_file)
    if not config.folders:
        raise NoApprovedFolders("no approved folders")
    policy = FilePolicy(config.folders, monotonic=time.monotonic)
    with ToolContext(
        policy=policy,
        clock=clock,
        limits=limits,
        deadline=time.monotonic() + RUN_TIMEOUT_SECONDS,
        monotonic=time.monotonic,
    ) as ctx:
        response = keyword_search(ctx, words, dates.dates, type_hints(words))
    return SearchResult(
        words=tuple(words), dates=dates, response=response, unavailable=policy.unavailable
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


def diagnose(config_file: Path | None = None) -> tuple[Check, ...]:
    """Check the config, each approved folder, Ollama, the model and Ollama's cloud setting.

    Every check runs even when an earlier one fails, except that a config that cannot be read
    stops everything, and the model and cloud checks need Ollama. Nothing is changed, no file in
    the folders is opened, and Ollama gets no chat request. The cloud setting comes from an
    undocumented endpoint, so it can only give a warning, never a failure.
    """
    path = config_file if config_file is not None else config_path()
    try:
        config = load_config(config_file)
    except ConfigError as e:
        return (Check(CheckArea.CONFIG, CheckStatus.FAIL, _sentence(str(e))),)
    checks: list[Check] = []

    def add(area: CheckArea, status: CheckStatus, message: str) -> None:
        checks.append(Check(area, status, message))

    if path.is_file():
        add(CheckArea.CONFIG, CheckStatus.OK, f"Config file: {path}")
    else:
        add(CheckArea.CONFIG, CheckStatus.OK, f"No config file yet at {path}. Using the defaults.")
    name = config.model.name.strip()
    if not name:
        add(
            CheckArea.CONFIG,
            CheckStatus.FAIL,
            "No model is set. Choose one with: filedora model set NAME",
        )

    checks.extend(_check_folders(config.folders))

    try:
        client = OllamaClient(config.model.base_url)
    except ModelError as e:
        add(CheckArea.OLLAMA, CheckStatus.FAIL, str(e))
        return (*checks, *_not_checked("Ollama is not available."))
    with client:
        try:
            version = client.version()
        except ModelError as e:
            add(CheckArea.OLLAMA, CheckStatus.FAIL, str(e))
            return (*checks, *_not_checked("Ollama is not available."))
        add(CheckArea.OLLAMA, CheckStatus.OK, f"Ollama {version} at {client.base_url}")

        if not name:
            add(CheckArea.MODEL, CheckStatus.SKIP, "Not checked: no model is set.")
        else:
            try:
                local = client.check_model(name)
            except ModelError as e:
                add(CheckArea.MODEL, CheckStatus.FAIL, str(e))
            else:
                add(
                    CheckArea.MODEL,
                    CheckStatus.OK,
                    f"{local.name} (digest {local.digest[:12]}) is installed, runs on this "
                    "computer and supports tool calling.",
                )

        try:
            disabled = client.cloud_disabled()
        except ModelError:
            disabled = None
    if disabled is True:
        add(CheckArea.CLOUD, CheckStatus.OK, "Ollama's cloud features are turned off.")
    elif disabled is False:
        add(
            CheckArea.CLOUD,
            CheckStatus.WARN,
            "Ollama's cloud features are on. FileDora refuses cloud models anyway; to turn "
            "them off, set OLLAMA_NO_CLOUD=1 and restart Ollama.",
        )
    else:
        add(
            CheckArea.CLOUD,
            CheckStatus.WARN,
            "Could not read Ollama's cloud setting. This Ollama may be too old to report it.",
        )
    return tuple(checks)


def _check_folders(folders: tuple[str, ...]) -> list[Check]:
    """Whether each approved folder can be searched. No file inside is opened."""
    if not folders:
        return [
            Check(
                CheckArea.FOLDER,
                CheckStatus.FAIL,
                "No approved folders. Add one with: filedora folders add PATH",
            )
        ]
    try:
        policy = FilePolicy(folders, monotonic=time.monotonic)
    except UnsupportedPlatformError as e:
        return [Check(CheckArea.FOLDER, CheckStatus.FAIL, str(e))]
    problems = {u.folder: u.reason for u in policy.unavailable}
    checks = []
    for folder in folders:
        if folder in problems:
            reason = problems[folder].replace("_", " ")
            checks.append(
                Check(CheckArea.FOLDER, CheckStatus.FAIL, f"{folder}: not available ({reason})")
            )
        else:
            checks.append(Check(CheckArea.FOLDER, CheckStatus.OK, folder))
    return checks


def _not_checked(why: str) -> tuple[Check, ...]:
    return (
        Check(CheckArea.MODEL, CheckStatus.SKIP, f"Not checked: {why}"),
        Check(CheckArea.CLOUD, CheckStatus.SKIP, f"Not checked: {why}"),
    )


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]
