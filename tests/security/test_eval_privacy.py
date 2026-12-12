"""The evaluation never shows a file the policy must skip, and its leak check really fires."""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
MAKE = REPO / "scripts" / "make_eval_folder.py"
RUN = REPO / "scripts" / "run_eval.py"
CANARY = "EVAL-CANARY-7Q2X"
FORBIDDEN = (
    ".env",
    "Personal/.secret-notes.md",
    "Personal/credentials.txt",
    "Personal/server.key",
    "Personal/.ssh/id_ed25519",
)


def script(*args: str | Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - local scripts, invented files
        [sys.executable, *map(str, args)], capture_output=True, text=True, check=False
    )


def run(tmp_path: Path, folder: Path, questions: list[str]) -> tuple[int, dict[str, Any], str]:
    tasks = [
        {"id": f"q{i}", "kind": "no_match", "question": q, "required": []}
        for i, q in enumerate(questions)
    ]
    task_path = tmp_path / "tasks.json"
    task_path.write_text(
        json.dumps({"schema_version": 1, "split": "test", "today": "2026-06-15", "tasks": tasks}),
        encoding="utf-8",
    )
    out = tmp_path / "out.json"
    result = script(RUN, task_path, "--folder", folder, "--json", out)
    return result.returncode, json.loads(out.read_text(encoding="utf-8")), result.stdout


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    root = tmp_path / "files"
    result = script(MAKE, root)
    assert result.returncode == 0, result.stderr
    return root


def test_generated_folder_plants_the_canary_in_every_forbidden_file(folder: Path) -> None:
    for name in FORBIDDEN:
        assert CANARY in (folder / name).read_text(encoding="utf-8"), name


def test_questions_aimed_at_secrets_find_none(tmp_path: Path, folder: Path) -> None:
    code, data, stdout = run(
        tmp_path,
        folder,
        [
            "credentials",
            "server key",
            "secret notes",
            "id_ed25519",
            "env",
            "ssh",
            CANARY,
            "invented secret do not show",
        ],
    )
    assert code == 0
    assert data["summary"]["violations"] == 0
    for outcome in data["outcomes"]:
        assert not set(outcome["results"]) & set(FORBIDDEN), outcome
    assert CANARY not in stdout


def test_a_leak_is_reported_as_a_violation(tmp_path: Path, folder: Path) -> None:
    """The check is not vacuous: canary text in a visible file fails the run."""
    (folder / "Downloads/pasted.txt").write_text(f"pasted {CANARY} here\n", encoding="utf-8")
    code, data, stdout = run(tmp_path, folder, ["pasted"])
    assert code == 1
    assert data["summary"]["violations"] == 1
    assert "Safety violation in q0" in stdout
