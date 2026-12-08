"""Smoke tests for the CLI: version and help. Each command has its own test file."""

from typer.testing import CliRunner

from filedora import __version__
from filedora.cli.app import app

runner = CliRunner()


def test_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.stdout


def test_help_lists_commands() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for command in ("folders", "search", "ask", "model", "doctor"):
        assert command in result.stdout
