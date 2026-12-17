"""Time FileDora's keyword search on generated files: cold, warm and cached, per thread count.

Only ever creates and searches its own invented files. Without a destination it makes a new
temporary folder and deletes it afterwards; a destination you give must be new or empty, and is
kept. For each thread count it writes a fresh set of files, so the first ("cold") search opens
files nothing has opened before, as on a first search after new files arrive (on Windows,
antivirus scanning makes first opens much slower). Then it runs the same search in a new run
("warm": the operating system has the files cached) and again in the same run ("cached": FileDora
keeps the text in memory).

Usage: uv run python scripts/bench_search.py [DEST] [--files N] [--threads 1,2,4]
"""

import argparse
import random
import shutil
import sys
import tempfile
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from filedora.clock import FixedClock
from filedora.engine.limits import TOOL_LIMITS
from filedora.policy.access import FilePolicy
from filedora.tools.baseline import keyword_search
from filedora.tools.context import ToolContext

WORDS = [
    "river",
    "lamp",
    "paper",
    "budget",
    "lentil",
    "soup",
    "harbor",
    "launch",
    "ticket",
    "invoice",
    "garden",
    "basil",
    "note",
    "plan",
    "quiet",
    "morning",
    "walk",
    "tea",
    "friend",
    "market",
    "chapter",
    "novel",
    "window",
    "bridge",
    "TaxReturn2025",
    "IMG_2041",
    "MeetingNotes",
    "café",
    "報告",
    "report-v2",
]
QUERY = ["basil", "harbor", "invoice"]
CLOCK = FixedClock(datetime(2026, 6, 15, 12, tzinfo=UTC))


def make_files(root: Path, count: int, seed: int) -> int:
    """Write ``count`` invented text files under ``root`` (which must be empty). Returns bytes."""
    rng = random.Random(seed)  # noqa: S311 - invented text, not security
    total = 0
    for i in range(count):
        folder = root / f"folder-{i % 40}" / f"part-{i % 6}"
        folder.mkdir(parents=True, exist_ok=True)
        text = " ".join(rng.choice(WORDS) for _ in range(rng.randint(20, 400)))
        suffix = ".md" if i % 2 else ".txt"
        with (folder / f"note-{i}{suffix}").open("x", encoding="utf-8") as handle:
            total += handle.write(text + "\n")
    return total


def timed_search(root: Path, threads: int, twice: bool = False) -> tuple[float, float]:
    """One run: the search's time, and (when ``twice``) a second search's time in the run."""
    limits = replace(TOOL_LIMITS, read_threads=threads)
    with ToolContext(
        policy=FilePolicy([str(root)]),
        clock=CLOCK,
        limits=limits,
        deadline=time.monotonic() + 600,
    ) as ctx:
        start = time.perf_counter()
        keyword_search(ctx, QUERY)
        first = time.perf_counter() - start
        second = 0.0
        if twice:
            start = time.perf_counter()
            keyword_search(ctx, QUERY[:2])
            second = time.perf_counter() - start
    return first, second


def check_destination(dest: Path) -> None:
    if dest.is_symlink() or (dest.exists() and not dest.is_dir()):
        raise ValueError("destination must be a folder, not a file or a link")
    if dest.exists() and any(dest.iterdir()):
        raise ValueError("destination must be new or empty: this script only uses its own files")


def run(dest: Path, files: int, thread_counts: list[int]) -> list[str]:
    lines = [
        f"{files} generated files per row; query: {' '.join(QUERY)}",
        "",
        "| Threads | Text MB | Cold s | Warm s | Cached s |",
        "|---|---|---|---|---|",
    ]
    for n, threads in enumerate(thread_counts):
        root = dest / f"threads-{threads}-{n}"
        root.mkdir(parents=True)
        size = make_files(root, files, seed=n)
        cold, _ = timed_search(root, threads)
        warm, cached = timed_search(root, threads, twice=True)
        row = f"| {threads} | {size / 1e6:.1f} | {cold:.2f} | {warm:.2f} | {cached:.2f} |"
        lines.append(row)
        print(row, file=sys.stderr, flush=True)
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", nargs="?", type=Path, help="a new or empty folder (kept)")
    parser.add_argument("--files", type=int, default=5000)
    parser.add_argument("--threads", default="1,2", help="comma-separated, such as 1,2,4")
    args = parser.parse_args(argv)
    try:
        thread_counts = [int(t) for t in args.threads.split(",")]
        if args.files < 1 or any(t < 1 for t in thread_counts):
            raise ValueError("--files and --threads must be positive")
        if args.dest is not None:
            check_destination(args.dest)
    except ValueError as exc:
        print(f"bench_search: {exc}", file=sys.stderr)
        return 2
    if args.dest is not None:
        args.dest.mkdir(parents=True, exist_ok=True)
        lines = run(args.dest, args.files, thread_counts)
    else:
        temp = Path(tempfile.mkdtemp(prefix="filedora-bench-"))
        try:
            lines = run(temp, args.files, thread_counts)
        finally:
            shutil.rmtree(temp)  # Only the folder this script just created.
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
