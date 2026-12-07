"""Typer application for the ``filedora`` command.

The CLI only parses input and displays results from the engine. Anything shown that could come
from the filesystem or the config goes through :func:`sanitize`.
"""

import json
from typing import Annotated, NoReturn

import typer

from filedora import __version__
from filedora.cli import ask_output, search_output
from filedora.cli.exit_codes import ExitCode
from filedora.cli.sanitize import sanitize
from filedora.config import ConfigError
from filedora.engine import service
from filedora.models.base import ModelError
from filedora.policy.folders import FolderRefused
from filedora.policy.paths import UnsupportedPlatformError
from filedora.types import TraceEvent

FOLDERS_JSON_SCHEMA_VERSION = 1

app = typer.Typer(
    name="filedora",
    help="Find files in folders you approve, using a local model.",
    no_args_is_help=True,
    add_completion=False,
    # Never print local variables in tracebacks: they could hold file contents or questions.
    pretty_exceptions_show_locals=False,
)
folders_app = typer.Typer(help="Manage approved folders.", no_args_is_help=True)
app.add_typer(folders_app, name="folders")
model_app = typer.Typer(help="Choose the local model.", no_args_is_help=True)
app.add_typer(model_app, name="model")


def _fail(message: str, code: ExitCode) -> NoReturn:
    typer.echo(f"Error: {sanitize(message)}", err=True)
    raise typer.Exit(code=code)


def _not_implemented(command: str) -> NoReturn:
    typer.echo(f"filedora {command}: not implemented yet", err=True)
    raise typer.Exit(code=ExitCode.INTERNAL_ERROR)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"filedora {__version__}")
        raise typer.Exit()


@app.callback()
def root(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_version_callback,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    """Find files in folders you approve, using a local model."""


@folders_app.command("add")
def folders_add(
    path: Annotated[str, typer.Argument(help="The folder to approve.")],
) -> None:
    """Validate and approve a folder."""
    try:
        result = service.add_folder(path)
    except ConfigError as e:
        _fail(f"config: {e}", ExitCode.USAGE_OR_CONFIG)
    except FolderRefused as e:
        _fail(f"refused: {e}", ExitCode.USAGE_OR_CONFIG)
    if result.already_approved:
        typer.echo(f"Already approved: {sanitize(result.folder)}")
    else:
        typer.echo(f"Approved: {sanitize(result.folder)}")


@folders_app.command("list")
def folders_list(
    json_output: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Show approved folders."""
    try:
        folders = service.list_folders()
    except ConfigError as e:
        _fail(f"config: {e}", ExitCode.USAGE_OR_CONFIG)
    if json_output:
        typer.echo(
            json.dumps(
                {"schema_version": FOLDERS_JSON_SCHEMA_VERSION, "folders": list(folders)},
                ensure_ascii=True,
                indent=2,
            )
        )
        return
    if not folders:
        typer.echo("No approved folders. Add one with: filedora folders add PATH")
        return
    for folder in folders:
        typer.echo(sanitize(folder))


@folders_app.command("remove")
def folders_remove(
    path: Annotated[str, typer.Argument(help="The approved folder to revoke.")],
) -> None:
    """Revoke a folder, even if it no longer exists."""
    try:
        removed = service.remove_folder(path)
    except ConfigError as e:
        _fail(f"config: {e}", ExitCode.USAGE_OR_CONFIG)
    except service.FolderNotApproved as e:
        _fail(str(e), ExitCode.USAGE_OR_CONFIG)
    typer.echo(f"Removed: {sanitize(removed)}")


@app.command()
def search(
    query: Annotated[str, typer.Argument(help="Words to look for in file names and text.")],
    json_output: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Plain keyword search, with no model."""
    try:
        result = service.search(query)
    except ConfigError as e:
        _fail(f"config: {e}", ExitCode.USAGE_OR_CONFIG)
    except service.NoApprovedFolders:
        _fail(
            "no approved folders. Add one with: filedora folders add PATH",
            ExitCode.USAGE_OR_CONFIG,
        )
    except service.NoSearchWords as e:
        _fail(str(e), ExitCode.USAGE_OR_CONFIG)
    except UnsupportedPlatformError as e:
        _fail(str(e), ExitCode.USAGE_OR_CONFIG)
    if json_output:
        typer.echo(search_output.to_json(result))
    else:
        for line in search_output.to_text(result):
            typer.echo(line)


@app.command()
def ask(
    question: Annotated[str, typer.Argument(help="What you are looking for, in your own words.")],
    json_output: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
    verbose: Annotated[
        bool, typer.Option("--verbose", help="Show each step on stderr (no file contents).")
    ] = False,
    model: Annotated[
        str | None, typer.Option("--model", help="Use this model for this question only.")
    ] = None,
) -> None:
    """Ask the local model to find files."""
    try:
        answer = service.ask(question, model=model, on_trace=_print_trace if verbose else None)
    except ConfigError as e:
        _fail(f"config: {e}", ExitCode.USAGE_OR_CONFIG)
    except service.NoApprovedFolders:
        _fail(
            "no approved folders. Add one with: filedora folders add PATH",
            ExitCode.USAGE_OR_CONFIG,
        )
    except service.NoModelSet:
        _fail(
            "no model is set. Choose one that supports tool calling with: filedora model set NAME",
            ExitCode.USAGE_OR_CONFIG,
        )
    except (service.EmptyInput, UnsupportedPlatformError) as e:
        _fail(str(e), ExitCode.USAGE_OR_CONFIG)
    except ModelError as e:
        _fail(str(e), ExitCode.MODEL_UNAVAILABLE)

    result = answer.result
    if verbose:
        typer.echo(ask_output.stats_line(result.stats), err=True)
    code = ask_output.exit_code(result)
    if json_output:
        typer.echo(ask_output.to_json(answer))
    elif code == ExitCode.OK:
        for line in ask_output.to_text(result):
            typer.echo(line)
    problem = ask_output.problem(result)
    if problem is not None:
        _fail(problem, code)


def _print_trace(event: TraceEvent) -> None:
    typer.echo(ask_output.trace_line(event), err=True)


@model_app.command("set")
def model_set(
    name: Annotated[
        str, typer.Argument(help="An installed Ollama model that supports tool calling.")
    ],
) -> None:
    """Check a model with Ollama and save it as the one to use."""
    try:
        local = service.set_model(name)
    except ConfigError as e:
        _fail(f"config: {e}", ExitCode.USAGE_OR_CONFIG)
    except service.EmptyInput as e:
        _fail(str(e), ExitCode.USAGE_OR_CONFIG)
    except ModelError as e:
        _fail(str(e), ExitCode.MODEL_UNAVAILABLE)
    typer.echo(f"Model set: {sanitize(local.name)}")


@app.command()
def doctor() -> None:
    """Check config, folders, Ollama and the model."""
    _not_implemented("doctor")


def main() -> None:
    app()
