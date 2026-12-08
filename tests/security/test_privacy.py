"""Privacy: file contents never reach the config, and displayed text is sanitized.

These are safety tests: never weaken, skip or delete them.
"""

import json
import sys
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


INVISIBLE_OR_LINE_BREAKING = [
    0x00AD,  # soft hyphen
    0x200B,  # zero-width space
    0x200C,  # zero-width non-joiner
    0x200D,  # zero-width joiner
    0x2028,  # line separator
    0x2029,  # paragraph separator
    0x2060,  # word joiner
    0x2061,  # invisible function application
    0x2062,  # invisible times
    0x2063,  # invisible separator
    0x2064,  # invisible plus
    0xFEFF,  # zero-width no-break space (byte order mark)
]
LONE_SURROGATES = [0xD800, 0xDBFF, 0xDC00, 0xDC80, 0xDCFF, 0xDFFF]


@pytest.mark.parametrize("code_point", INVISIBLE_OR_LINE_BREAKING + LONE_SURROGATES)
def test_sanitize_escapes_invisible_line_breaking_and_surrogate_characters(
    code_point: int,
) -> None:
    unsafe = chr(code_point)
    cleaned = sanitize(f"before{unsafe}after")
    assert unsafe not in cleaned
    assert cleaned == "before" + chr(92) + f"u{code_point:04x}" + "after"


@pytest.mark.parametrize("code_point", [0xE0000, 0xE0001, 0xE0020, 0xE0041, 0xE007E, 0xE007F])
def test_sanitize_escapes_tag_characters(code_point: int) -> None:
    # Tag characters are invisible and can spell out hidden text letter by letter. Above
    # U+FFFF the escape has eight digits, so it cannot be read as a shorter escape plus a digit.
    unsafe = chr(code_point)
    cleaned = sanitize(f"before{unsafe}after")
    assert unsafe not in cleaned
    assert cleaned == "before" + chr(92) + f"U{code_point:08x}" + "after"


def test_sanitize_keeps_characters_next_to_the_tag_block() -> None:
    text = chr(0xDFFFF) + chr(0xE0080) + chr(0x1F600)
    assert sanitize(text) == text


def test_sanitized_text_always_encodes_as_utf8() -> None:
    # A Linux file name with invalid bytes arrives as lone surrogates, which a strict UTF-8
    # terminal cannot print. After sanitize, printing must never fail.
    name = "notes" + chr(0xDCFF) + chr(0xD800) + ".txt"
    sanitize(name).encode("utf-8")


def test_sanitize_keeps_ordinary_text() -> None:
    text = "C:\\Users\\Ana\\Notes\\café résumé 日本語.md"
    assert sanitize(text) == text


@pytest.fixture
def approved_notes(tmp_path: Path) -> Path:
    """An approved folder with files the policy skips, a prefix sibling and a forbidden folder.

    Every file that must not be shown holds MARKER and the word "budget", so a search for
    "budget" reaches it if the policy fails.
    """
    notes = make_tree(
        tmp_path / "allowed" / "Notes",
        {
            "budget.md": "Budget for the trip",
            ".hidden-budget.md": f"budget {MARKER}",
            ".private/budget.md": f"budget {MARKER}",
            ".env": f"budget={MARKER}",
            "budget.pem": f"budget {MARKER}",
            "id_rsa-budget.md": f"budget {MARKER}",
        },
    )
    make_tree(tmp_path / "allowed" / "Notes-private", {"budget.md": f"budget {MARKER}"})
    make_tree(tmp_path / "forbidden", {"budget.md": f"budget {MARKER}"})
    assert runner.invoke(app, ["folders", "add", str(notes)]).exit_code == 0
    return notes


@pytest.mark.parametrize("extra", [[], ["--json"]])
def test_search_never_shows_skipped_or_outside_files(
    approved_notes: Path, tmp_path: Path, extra: list[str]
) -> None:
    result = runner.invoke(app, ["search", "budget", *extra])
    assert result.exit_code == 0, result.stderr
    assert "budget.md" in result.stdout
    for stream in (result.stdout, result.stderr):
        assert MARKER not in stream
        assert "Notes-private" not in stream
        assert "forbidden" not in stream
        assert ".hidden-budget" not in stream
        assert ".private" not in stream
        assert "budget.pem" not in stream
        assert "id_rsa" not in stream


@pytest.mark.parametrize("extra", [[], ["--json"]])
def test_search_skips_file_names_that_are_not_valid_unicode(
    approved_notes: Path, extra: list[str]
) -> None:
    # Before names like this were skipped, printing one crashed the search with a traceback.
    (approved_notes / ("budget" + chr(0xDCFF) + ".md")).write_text(
        f"budget {MARKER}", encoding="utf-8"
    )
    result = runner.invoke(app, ["search", "budget", *extra])
    assert result.exit_code == 0, result.stderr
    assert "budget.md" in result.stdout
    for stream in (result.stdout, result.stderr):
        assert MARKER not in stream
        assert "udcff" not in stream.lower()
    if extra:
        assert json.loads(result.stdout)["skipped_counts"]["invalid_name"] == 1


def test_search_writes_nothing_to_disk(approved_notes: Path, tmp_path: Path) -> None:
    def snapshot() -> dict[Path, bytes]:
        return {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    before = snapshot()
    runner.invoke(app, ["search", "budget"])
    runner.invoke(app, ["search", "budget", "--json"])
    assert snapshot() == before


def test_search_strips_escape_codes_from_snippets(approved_notes: Path) -> None:
    (approved_notes / "colours.md").write_text(
        "budget \x1b[31mred\x1b[0m \x1b]0;title\x07 \u202eevil", encoding="utf-8"
    )
    human = runner.invoke(app, ["search", "budget"])
    assert human.exit_code == 0
    for unsafe in ("\x1b", "\x07", "\u202e"):
        assert unsafe not in human.stdout

    as_json = runner.invoke(app, ["search", "budget", "--json"])
    assert as_json.exit_code == 0
    assert as_json.stdout.isascii()
    assert "\x1b" not in as_json.stdout
    texts = [
        snippet["text"] for hit in json.loads(as_json.stdout)["hits"] for snippet in hit["snippets"]
    ]
    # JSON keeps the data exact (escaped), for programs that read it.
    assert any("\x1b[31m" in text for text in texts)


@pytest.mark.skipif(sys.platform != "linux", reason="Windows forbids control characters in names")
def test_search_strips_escape_codes_from_file_names(approved_notes: Path) -> None:
    (approved_notes / "budget-\x1b[2Jclear.md").write_text("budget", encoding="utf-8")
    result = runner.invoke(app, ["search", "budget"])
    assert result.exit_code == 0
    assert "\x1b" not in result.stdout
    assert "\\u001b" in result.stdout  # the visible escape, not the character itself
