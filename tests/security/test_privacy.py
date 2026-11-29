"""Privacy: file contents never reach the config, and displayed text is sanitized.

These are safety tests: never weaken or skip them.
"""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from filedora.cli.app import app
from filedora.cli.sanitize import sanitize
from tests.fixtures import make_tree

runner = CliRunner()
MARKER = "MARKER-7f3c9a1e-do-not-leak"


def test_file_contents_never_reach_config_or_output(tmp_path: Path) -> None:
    notes = make_tree(tmp_path / "allowed" / "Notes", {"secret.md": MARKER, "a.txt": "hello"})
    outputs = [
        runner.invoke(app, ["folders", "add", str(notes)]),
        runner.invoke(app, ["folders", "list"]),
        runner.invoke(app, ["folders", "remove", str(notes)]),
    ]
    for result in outputs:
        assert MARKER not in result.stdout
        assert MARKER not in result.stderr
    for created in (tmp_path / "config").rglob("*"):
        if created.is_file():
            assert MARKER not in created.read_text(encoding="utf-8", errors="replace")


@pytest.mark.parametrize(
    "unsafe",
    ["\x1b", "\x1b[31m", "\x07", "\x00", "\r", "\n", "\t", "\x7f", "\x9b", "\u202e", "\u2066"],
)
def test_sanitize_removes_control_and_bidi_characters(unsafe: str) -> None:
    cleaned = sanitize(f"before{unsafe}after")
    assert unsafe not in cleaned
    assert cleaned.startswith("before")
    assert cleaned.endswith("after")


def test_sanitize_keeps_ordinary_text() -> None:
    text = "C:\\Users\\Ana\\Notes\\café résumé 日本語.md"
    assert sanitize(text) == text
