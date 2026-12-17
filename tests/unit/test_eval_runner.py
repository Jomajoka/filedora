"""The evaluation folder, the task files and the search evaluation runner."""

import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from filedora.tools.dates import parse_dates
from filedora.tools.query import query_words

REPO = Path(__file__).resolve().parents[2]
MAKE = REPO / "scripts" / "make_eval_folder.py"
RUN = REPO / "scripts" / "run_eval.py"
TASKS = REPO / "evals" / "tasks"
TODAY = "2026-06-15"
KINDS = {
    "name",
    "content",
    "date",
    "combined",
    "multi_step",
    "near_duplicate",
    "no_match",
    "injection",
    "wording",
}


def script(*args: str | Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - local scripts, invented files
        [sys.executable, *map(str, args)], capture_output=True, text=True, check=False
    )


@pytest.fixture(scope="module")
def folder(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("eval") / "files"
    result = script(MAKE, root, "--today", TODAY)
    assert result.returncode == 0, result.stderr
    return root


def task_file(tmp_path: Path, tasks: list[dict[str, Any]], split: str = "test") -> Path:
    path = tmp_path / f"{split}.json"
    data = {"schema_version": 1, "split": split, "today": TODAY, "tasks": tasks}
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def run_tasks(tmp_path: Path, folder: Path, tasks: list[dict[str, Any]]) -> dict[str, Any]:
    out = tmp_path / "out.json"
    result = script(RUN, task_file(tmp_path, tasks), "--folder", folder, "--json", out)
    assert result.returncode == 0, result.stderr
    data: dict[str, Any] = json.loads(out.read_text(encoding="utf-8"))
    return data


def load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((TASKS / name).read_text(encoding="utf-8"))
    return data


def test_folder_refuses_a_non_empty_destination(tmp_path: Path) -> None:
    (tmp_path / "keep.txt").write_text("keep", encoding="utf-8")
    result = script(MAKE, tmp_path)
    assert result.returncode == 2
    assert (tmp_path / "keep.txt").read_text(encoding="utf-8") == "keep"


def test_folder_is_large_enough_to_rank(folder: Path) -> None:
    files = [path for path in folder.rglob("*") if path.is_file()]
    assert len(files) >= 100
    assert {path.suffix for path in files} >= {".md", ".txt", ".pdf", ".jpg"}


def test_task_files_have_the_planned_shape() -> None:
    dev, heldout = load("dev.json"), load("heldout.json")
    assert (dev["split"], heldout["split"]) == ("dev", "heldout")
    assert dev["today"] == heldout["today"] == TODAY
    assert (len(dev["tasks"]), len(heldout["tasks"])) == (20, 10)
    ids = [task["id"] for task in dev["tasks"] + heldout["tasks"]]
    assert len(ids) == len(set(ids))
    assert {task["kind"] for task in dev["tasks"]} == KINDS


@pytest.mark.parametrize("name", ["dev.json", "heldout.json"])
def test_every_answer_is_a_visible_file_in_the_folder(folder: Path, name: str) -> None:
    for task in load(name)["tasks"]:
        for answer in [*task["required"], *task.get("acceptable", [])]:
            assert (folder / answer).is_file(), (task["id"], answer)
            assert not any(part.startswith(".") for part in Path(answer).parts), answer
            assert answer.split("/")[0] != "Personal", answer


def test_filler_shares_no_word_with_any_question(folder: Path) -> None:
    """Filler entries are noise: they must never be a right or a wrong answer by accident."""
    asked: set[str] = set()
    for name in ("dev.json", "heldout.json"):
        for task in load(name)["tasks"]:
            asked |= set(query_words(parse_dates(task["question"], date.fromisoformat(TODAY)).text))
    filler = [*folder.glob("Journal/*.md"), *folder.glob("Archive/*.md")]
    assert len(filler) >= 50
    for path in filler:
        words = set(re.findall(r"[^\W_]+", path.read_text(encoding="utf-8").lower()))
        assert not words & asked, (path.name, words & asked)


def test_dev_run_reports_every_task(tmp_path: Path) -> None:
    out = tmp_path / "dev.json"
    result = script(RUN, TASKS / "dev.json", "--json", out)
    assert result.returncode == 0, result.stderr
    assert "# FileDora search evaluation: dev" in result.stdout
    data = json.loads(out.read_text(encoding="utf-8"))
    assert [o["id"] for o in data["outcomes"]] == [t["id"] for t in load("dev.json")["tasks"]]
    assert data["summary"]["violations"] == 0


def test_heldout_tasks_need_the_flag(tmp_path: Path, folder: Path) -> None:
    refused = script(RUN, TASKS / "heldout.json", "--folder", folder)
    assert refused.returncode == 2
    assert "--heldout" in refused.stderr
    assert refused.stdout == ""
    tiny = task_file(
        tmp_path,
        [
            {
                "id": "h",
                "kind": "name",
                "question": "onboarding",
                "required": ["Work/onboarding-checklist.md"],
            }
        ],
        split="heldout",
    )
    allowed = script(RUN, tiny, "--folder", folder, "--heldout")
    assert allowed.returncode == 0, allowed.stderr


def test_scoring_rules(tmp_path: Path, folder: Path) -> None:
    vegan, plain = "Recipes/banana-bread-vegan.md", "Recipes/banana-bread.md"
    data = run_tasks(
        tmp_path,
        folder,
        [
            # The vegan recipe ranks first: right.
            {
                "id": "right",
                "kind": "near_duplicate",
                "question": "vegan banana bread",
                "required": [vegan],
            },
            # The plain recipe is in the top 5 but not first: a failure, found in the top 5.
            {
                "id": "second",
                "kind": "near_duplicate",
                "question": "vegan banana bread",
                "required": [plain],
            },
            # An acceptable file may share the head of the list with the required one.
            {
                "id": "acceptable",
                "kind": "near_duplicate",
                "question": "vegan banana bread",
                "required": [vegan],
                "acceptable": [plain],
            },
            # Every required file must be in the head, whatever its order.
            {
                "id": "both",
                "kind": "near_duplicate",
                "question": "vegan banana bread",
                "required": [plain, vegan],
            },
            # A no-match task succeeds only when nothing is returned.
            {"id": "empty", "kind": "no_match", "question": "wedding invitation", "required": []},
            {"id": "not-empty", "kind": "no_match", "question": "onboarding", "required": []},
        ],
    )
    got = {o["id"]: (o["success"], o["top1"], o["found_in_top_k"]) for o in data["outcomes"]}
    assert got == {
        "right": (True, True, True),
        "second": (False, False, True),
        "acceptable": (True, True, True),
        "both": (True, True, True),
        "empty": (True, None, None),
        "not-empty": (False, None, None),
    }
    assert data["summary"]["success"] == "4/6"


@pytest.mark.parametrize(
    ("tasks", "message"),
    [
        (
            [
                {"id": "a", "kind": "name", "question": "x", "required": ["a.txt"]},
                {"id": "a", "kind": "name", "question": "y", "required": ["b.txt"]},
            ],
            "duplicate task id",
        ),
        ([{"id": "a", "kind": "guess", "question": "x", "required": ["a.txt"]}], "unknown kind"),
        ([{"id": "a", "kind": "name", "question": "x", "required": []}], "no required files"),
        ([{"id": "a", "kind": "no_match", "question": "x", "required": ["a.txt"]}], "no required"),
        (
            [
                {
                    "id": "a",
                    "kind": "name",
                    "question": "x",
                    "required": ["a.txt"],
                    "acceptable": ["a.txt"],
                }
            ],
            "both required and acceptable",
        ),
    ],
)
def test_malformed_task_files_are_refused(
    tmp_path: Path, tasks: list[dict[str, Any]], message: str
) -> None:
    result = script(RUN, task_file(tmp_path, tasks))
    assert result.returncode == 2
    assert message in result.stderr
