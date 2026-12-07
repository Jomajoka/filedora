"""Smoke tests for the milestone 0 CLI stub."""

import pytest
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


@pytest.mark.parametrize(
    "args",
    [
        # `search`, `ask` and `model set` are implemented; tests/unit/test_cli_search.py,
        # test_cli_ask.py, test_cli_model.py and tests/security/test_ask_privacy.py cover them.
        ["doctor"],
    ],
)
def test_stubs_report_not_implemented(args: list[str]) -> None:
    result = runner.invoke(app, args)
    assert result.exit_code == 1
    assert "not implemented yet" in result.stderr
