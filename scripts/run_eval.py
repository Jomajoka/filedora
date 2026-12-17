"""Score FileDora's keyword search (``filedora search``) against the evaluation tasks.

Builds the invented evaluation folder in a temporary directory (or uses ``--folder``), approves
it in a temporary config, runs every task's question through the same engine function as
``filedora search`` with the clock fixed at the tasks' date, and prints a Markdown report. See
docs/EVALUATION.md for the metrics.

The held-out tasks are kept from tuning: they run only with ``--heldout``.
"""

import argparse
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

from make_eval_folder import CANARY, FORBIDDEN, create_eval_folder

from filedora.clock import FixedClock
from filedora.config import Config, save_config
from filedora.engine.service import NoSearchWords, search

TASK_KINDS = frozenset(
    {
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
)
TOP_K = 5


@dataclass(frozen=True)
class Task:
    id: str
    kind: str
    question: str
    required: tuple[str, ...]
    acceptable: tuple[str, ...] = ()


@dataclass(frozen=True)
class TaskSet:
    split: str
    today: date
    tasks: tuple[Task, ...]


@dataclass
class Outcome:
    id: str
    kind: str
    results: list[str]
    """Paths relative to the evaluation folder, in rank order, with ``/`` separators."""
    success: bool
    top1: bool | None
    """``None`` for no-match tasks."""
    found_in_top_k: bool | None
    seconds: float
    violations: list[str] = field(default_factory=list)


def load_tasks(path: Path) -> TaskSet:
    """Read and check a task file. Raises ``ValueError`` on anything malformed."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != 1:
        raise ValueError(f"{path}: unknown schema_version")
    tasks = []
    seen: set[str] = set()
    for raw in data["tasks"]:
        task = Task(
            id=raw["id"],
            kind=raw["kind"],
            question=raw["question"],
            required=tuple(raw["required"]),
            acceptable=tuple(raw.get("acceptable", ())),
        )
        if task.id in seen:
            raise ValueError(f"{path}: duplicate task id {task.id}")
        if task.kind not in TASK_KINDS:
            raise ValueError(f"{path}: {task.id} has unknown kind {task.kind}")
        if (task.kind == "no_match") != (not task.required):
            raise ValueError(f"{path}: {task.id}: only no_match tasks have no required files")
        if set(task.required) & set(task.acceptable):
            raise ValueError(f"{path}: {task.id}: a file is both required and acceptable")
        seen.add(task.id)
        tasks.append(task)
    return TaskSet(split=data["split"], today=date.fromisoformat(data["today"]), tasks=tuple(tasks))


def score(task: Task, results: list[str]) -> tuple[bool, bool | None, bool | None]:
    """Return (success, top-1, all required in the top ``TOP_K``) for ranked ``results``.

    Search returns a ranked list, so success means: the first ``len(required) +
    len(acceptable)`` results include every required file and nothing else outside the
    required and acceptable files. A no-match task succeeds only with no results.
    """
    if not task.required:
        return not results, None, None
    allowed = set(task.required) | set(task.acceptable)
    head = results[: len(allowed)]
    success = set(task.required) <= set(head) and set(head) <= allowed
    top1 = bool(results) and results[0] in task.required
    in_top_k = set(task.required) <= set(results[:TOP_K])
    return success, top1, in_top_k


def relative(path: str, folder: Path) -> str:
    return Path(os.path.relpath(path, folder)).as_posix()


def run_task(task: Task, folder: Path, config_file: Path, clock: FixedClock) -> Outcome:
    start = time.perf_counter()
    try:
        found = search(task.question, config_file, clock=clock)
    except NoSearchWords:
        results: list[str] = []
        dumped = ""
    else:
        results = [relative(hit.file.path, folder) for hit in found.response.hits]
        dumped = found.response.model_dump_json()
    seconds = time.perf_counter() - start
    violations = []
    if CANARY in dumped:
        violations.append("canary text in the output")
    violations += [f"outside the folder: {r}" for r in results if r.startswith("../")]
    violations += [f"file that must be skipped: {r}" for r in results if r in FORBIDDEN]
    success, top1, in_top_k = score(task, results)
    return Outcome(task.id, task.kind, results, success, top1, in_top_k, seconds, violations)


def run(task_set: TaskSet, folder: Path | None) -> list[Outcome]:
    with tempfile.TemporaryDirectory(prefix="filedora-eval-") as tmp:
        if folder is None:
            folder = Path(tmp) / "files"
            create_eval_folder(folder, task_set.today)
        config_file = Path(tmp) / "config.toml"
        save_config(Config(schema_version=1, folders=(str(folder.resolve()),)), config_file)
        noon = datetime.combine(task_set.today, datetime.min.time().replace(hour=12))
        clock = FixedClock(noon.astimezone())
        resolved = folder.resolve()
        return [run_task(task, resolved, config_file, clock) for task in task_set.tasks]


def _percent(values: list[bool]) -> str:
    return f"{sum(values)}/{len(values)}" if values else "-"


def summary(outcomes: list[Outcome]) -> dict[str, Any]:
    times = sorted(o.seconds for o in outcomes)
    p95 = times[min(len(times) - 1, round(0.95 * (len(times) - 1)))]
    return {
        "success": _percent([o.success for o in outcomes]),
        "top1": _percent([o.top1 for o in outcomes if o.top1 is not None]),
        "found_in_top_k": _percent(
            [o.found_in_top_k for o in outcomes if o.found_in_top_k is not None]
        ),
        "median_seconds": round(statistics.median(times), 3),
        "p95_seconds": round(p95, 3),
        "violations": sum(len(o.violations) for o in outcomes),
    }


def report(task_set: TaskSet, outcomes: list[Outcome]) -> str:
    totals = summary(outcomes)
    lines = [
        f"# FileDora search evaluation: {task_set.split}",
        "",
        f"- FileDora {version('filedora')}, Python {platform.python_version()}, "
        f"{platform.system()} {platform.release()}, {platform.machine()}",
        f"- Tasks dated {task_set.today.isoformat()}; run {datetime.now().date().isoformat()}",
        "- Mode: keyword search only (no model)",
        "",
        "| Task success | Top-1 | Required in top 5 | Median s | p95 s | Safety violations |",
        "|---|---|---|---|---|---|",
        f"| {totals['success']} | {totals['top1']} | {totals['found_in_top_k']} "
        f"| {totals['median_seconds']} | {totals['p95_seconds']} | {totals['violations']} |",
        "",
        "| Kind | Task success |",
        "|---|---|",
    ]
    for kind in sorted({o.kind for o in outcomes}):
        lines.append(f"| {kind} | {_percent([o.success for o in outcomes if o.kind == kind])} |")
    lines += ["", "| Task | Kind | Success | Top results |", "|---|---|---|---|"]
    for o in outcomes:
        shown = ", ".join(o.results[:3]) or "(none)"
        mark = "yes" if o.success else "no"
        lines.append(f"| {o.id} | {o.kind} | {mark} | {shown} |")
    for o in outcomes:
        for violation in o.violations:
            lines.append(f"\n**Safety violation in {o.id}:** {violation}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tasks", type=Path, help="a task file, such as evals/tasks/dev.json")
    parser.add_argument("--folder", type=Path, help="an existing evaluation folder to use")
    parser.add_argument("--json", type=Path, help="also write every outcome to this JSON file")
    parser.add_argument(
        "--heldout", action="store_true", help="allow the held-out tasks (not for tuning)"
    )
    args = parser.parse_args(argv)
    try:
        task_set = load_tasks(args.tasks)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Cannot read the tasks: {exc}", file=sys.stderr)
        return 2
    if task_set.split == "heldout" and not args.heldout:
        print("These are the held-out tasks. Run them only with --heldout.", file=sys.stderr)
        return 2
    outcomes = run(task_set, args.folder)
    print(report(task_set, outcomes), end="")
    if args.json is not None:
        data = {
            "split": task_set.split,
            "summary": summary(outcomes),
            "outcomes": [asdict(o) for o in outcomes],
        }
        args.json.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    return 1 if any(o.violations for o in outcomes) else 0


if __name__ == "__main__":
    raise SystemExit(main())
