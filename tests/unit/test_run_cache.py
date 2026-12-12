"""One scan and at most one read per file in each run (question), on generated dummy folders.

The tool context keeps the first scan and the text read through the policy for the rest of the
run, so repeated searches neither walk the folders again nor reread files. A new run starts
empty. The cache changes speed only: results must be the same as without it.
"""

import sys
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from filedora.clock import FixedClock
from filedora.engine.agent import run_agent
from filedora.engine.limits import TOOL_LIMITS
from filedora.models.fake import FakeModelClient, tool_call_reply
from filedora.policy.access import FileEntry, FilePolicy, ScanResult
from filedora.tools.baseline import keyword_search
from filedora.tools.context import ToolContext, ToolLimits
from filedora.tools.read import read_file
from filedora.tools.schemas import ReadFileArgs, SearchFilesArgs, SearchTextArgs, parse_args
from filedora.tools.search import search_files, search_text
from filedora.tools.words import WordStats, word_stats
from filedora.types import ReadResponse, SearchResponse, ToolError
from tests.fixtures import make_tree

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))


class CountingPolicy(FilePolicy):
    """The real file policy, counting scans and reads per file name."""

    def __init__(self, folders: list[str]) -> None:
        super().__init__(folders)
        self.scans = 0
        self.reads: Counter[str] = Counter()

    def scan(self, *, max_entries: int, deadline: float | None = None) -> ScanResult:
        self.scans += 1
        return super().scan(max_entries=max_entries, deadline=deadline)

    def read_text(self, entry: FileEntry, *, max_bytes: int) -> str:
        self.reads[entry.name] += 1
        return super().read_text(entry, max_bytes=max_bytes)


@pytest.fixture
def notes(tmp_path: Path) -> Path:
    root = make_tree(
        tmp_path / "allowed" / "Notes",
        {
            "budget.md": "Budget for December\nRent and paper\n",
            "rent.txt": "Rent is due on the first\n",
            "dal.md": "Dal recipe: lentils and cumin\n",
            "photo.jpg": "not really a photo",
        },
    )
    (root / "latin1.txt").write_bytes(b"Budget caf\xe9\n")
    return root.resolve()


def context(folder: Path, limits: ToolLimits = TOOL_LIMITS) -> tuple[ToolContext, CountingPolicy]:
    policy = CountingPolicy([str(folder)])
    return ToolContext(policy=policy, clock=FixedClock(NOW), limits=limits), policy


def files(ctx: ToolContext, **raw: Any) -> SearchResponse:
    args = parse_args(SearchFilesArgs, raw)
    assert isinstance(args, SearchFilesArgs), args
    return search_files(ctx, args)


def text(ctx: ToolContext, **raw: Any) -> SearchResponse:
    args = parse_args(SearchTextArgs, raw)
    assert isinstance(args, SearchTextArgs), args
    return search_text(ctx, args)


def read(ctx: ToolContext, **raw: Any) -> ReadResponse | ToolError:
    args = parse_args(ReadFileArgs, raw)
    assert isinstance(args, ReadFileArgs), args
    return read_file(ctx, args)


def test_searches_in_one_run_scan_the_folders_once(notes: Path) -> None:
    ctx, policy = context(notes)
    files(ctx, name_terms=["budget"])
    text(ctx, terms=["rent"])
    text(ctx, terms=["cumin"])
    keyword_search(ctx, ["paper"])
    assert policy.scans == 1


def test_each_file_is_read_at_most_once_per_run(notes: Path) -> None:
    ctx, policy = context(notes)
    first = text(ctx, terms=["rent"])
    text(ctx, terms=["budget"])
    keyword_search(ctx, ["lentils"])
    budget = next(hit for hit in first.hits if hit.file.name == "budget.md")
    assert isinstance(read(ctx, file_id=budget.file.file_id), ReadResponse)
    assert set(policy.reads.values()) == {1}
    assert set(policy.reads) == {"budget.md", "rent.txt", "dal.md", "latin1.txt"}


def test_skipped_files_are_not_retried_and_stay_counted(notes: Path) -> None:
    ctx, policy = context(notes)
    first = text(ctx, terms=["budget"])
    again = text(ctx, terms=["budget"])
    assert first.skipped_counts == again.skipped_counts == {"not_text": 1}
    assert policy.reads["latin1.txt"] == 1


def without_ids(response: SearchResponse) -> tuple[Any, ...]:
    """A response without file IDs, which depend on the order of earlier calls in the run."""
    hits = [(hit.file.path, hit.matched_on, hit.snippets) for hit in response.hits]
    return hits, response.truncated, response.skipped_counts


def test_files_over_the_size_limit_are_never_opened(notes: Path) -> None:
    make_tree(notes, {"big.md": "budget " * 100})
    ctx, policy = context(notes, replace(TOOL_LIMITS, max_file_bytes=200))
    response = text(ctx, terms=["budget"])
    keyword_search(ctx, ["budget"])
    assert response.skipped_counts == {"not_text": 1, "too_large": 1}
    assert policy.reads["big.md"] == 0


def test_results_are_the_same_with_the_cache(notes: Path) -> None:
    ctx, _ = context(notes)
    text(ctx, terms=["rent"])
    keyword_search(ctx, ["budget"])
    assert without_ids(text(ctx, terms=["rent"])) == without_ids(
        text(context(notes)[0], terms=["rent"])
    )
    assert without_ids(keyword_search(ctx, ["budget", "rent"])) == without_ids(
        keyword_search(context(notes)[0], ["budget", "rent"])
    )


def test_text_past_the_cap_is_read_again_with_the_same_results(notes: Path) -> None:
    ctx, policy = context(notes, replace(TOOL_LIMITS, max_cached_text_bytes=0))
    first = text(ctx, terms=["rent"])
    again = text(ctx, terms=["rent"])
    assert first == again
    assert policy.reads["rent.txt"] == 2
    assert policy.scans == 1


def test_the_cap_limits_the_text_kept(notes: Path) -> None:
    # Room for about one small file: some files are kept, the others are read again. Which
    # ones depends on the scan order, which differs between file systems.
    cap = sys.getsizeof((notes / "budget.md").read_text(encoding="utf-8"))
    ctx, policy = context(notes, replace(TOOL_LIMITS, max_cached_text_bytes=cap))
    text(ctx, terms=["budget"])
    text(ctx, terms=["budget"])
    assert 0 < ctx.cached_text_bytes <= cap
    readable = [policy.reads[name] for name in ("budget.md", "rent.txt", "dal.md")]
    assert 1 in readable
    assert 2 in readable
    assert policy.reads["latin1.txt"] == 1


def test_each_run_starts_empty(notes: Path) -> None:
    first_ctx, first_policy = context(notes)
    text(first_ctx, terms=["rent"])
    second_ctx, second_policy = context(notes)
    text(second_ctx, terms=["rent"])
    assert first_policy.scans == second_policy.scans == 1
    assert second_policy.reads["rent.txt"] == 1


def test_a_file_added_during_a_run_is_seen_by_the_next_run(notes: Path) -> None:
    ctx, _ = context(notes)
    assert files(ctx, name_terms=["later"]).hits == ()
    make_tree(notes, {"later.md": "added later"})
    assert files(ctx, name_terms=["later"]).hits == ()
    assert [hit.file.name for hit in files(context(notes)[0], name_terms=["later"]).hits] == [
        "later.md"
    ]


def test_an_agent_run_scans_once_and_reads_each_file_once(notes: Path) -> None:
    policy = CountingPolicy([str(notes)])
    model = FakeModelClient(
        [
            tool_call_reply("search_files", {"name_terms": ["budget"]}),
            tool_call_reply("search_text", {"terms": ["rent"]}),
            tool_call_reply("search_text", {"terms": ["paper"]}),
            tool_call_reply("read_file", {"file_id": "f1"}),
            tool_call_reply("finish", {"file_ids": ["f1"]}),
        ]
    )
    result = run_agent("where is my budget", model=model, policy=policy, clock=FixedClock(NOW))
    assert result.status == "ok"
    assert policy.scans == 1
    assert set(policy.reads.values()) == {1}


def test_each_text_is_split_into_words_once_per_run(
    notes: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    splits: Counter[str] = Counter()

    def counting(text: str) -> WordStats:
        splits[text] += 1
        return word_stats(text)

    monkeypatch.setattr("filedora.tools.context.word_stats", counting)
    ctx, _ = context(notes)
    first = keyword_search(ctx, ["budget", "rent"])
    again = keyword_search(ctx, ["dal", "rent"])
    assert first.hits and again.hits
    assert splits
    assert set(splits.values()) == {1}


def test_words_past_the_cap_are_split_again_with_the_same_results(notes: Path) -> None:
    ctx, _ = context(notes, replace(TOOL_LIMITS, max_cached_text_bytes=0))
    first = keyword_search(ctx, ["rent"])
    assert keyword_search(ctx, ["rent"]) == first
    assert ctx.cached_text_bytes == 0


class ThreadRecordingPolicy(CountingPolicy):
    """Also records which thread read each file, and can move a fake clock on each read."""

    def __init__(
        self,
        folders: list[str],
        on_read: Callable[[], None] | None = None,
        monotonic: Callable[[], float] | None = None,
    ) -> None:
        super().__init__(folders)
        if monotonic is not None:
            self._monotonic = monotonic  # The scan must see the same fake clock as the run.
        self.threads: list[str] = []
        self.on_read = on_read

    def read_text(self, entry: FileEntry, *, max_bytes: int) -> str:
        self.threads.append(threading.current_thread().name)
        if self.on_read is not None:
            self.on_read()
        return super().read_text(entry, max_bytes=max_bytes)


@pytest.fixture
def many(tmp_path: Path) -> Path:
    files = {f"note-{i:03}.md": f"basil note {i}\n" + "harbor " * (i % 7) for i in range(120)}
    files.update({"bad.txt": "", "photo.jpg": "not a photo"})
    root = make_tree(tmp_path / "allowed" / "Many", files)
    (root / "bad.txt").write_bytes(b"\xff\xfe not utf-8 \x00")
    return root.resolve()


@pytest.mark.parametrize("threads", [2, 4])
def test_reading_on_threads_gives_the_same_results(many: Path, threads: int) -> None:
    one, _ = context(many, replace(TOOL_LIMITS, read_threads=1))
    more, policy = context(many, replace(TOOL_LIMITS, read_threads=threads))
    with one, more:
        assert without_ids(keyword_search(more, ["basil", "harbor"])) == without_ids(
            keyword_search(one, ["basil", "harbor"])
        )
    assert set(policy.reads.values()) == {1}  # Each file read once, on whichever thread.


def test_threads_read_through_the_policy_and_one_thread_reads_inline(many: Path) -> None:
    policy = ThreadRecordingPolicy([str(many)])
    ctx = ToolContext(
        policy=policy, clock=FixedClock(NOW), limits=replace(TOOL_LIMITS, read_threads=2)
    )
    with ctx:
        keyword_search(ctx, ["basil"])
    assert {name.startswith("filedora-read") for name in policy.threads} == {True}

    inline = ThreadRecordingPolicy([str(many)])
    ctx = ToolContext(
        policy=inline, clock=FixedClock(NOW), limits=replace(TOOL_LIMITS, read_threads=1)
    )
    with ctx:
        keyword_search(ctx, ["basil"])
    assert set(inline.threads) == {threading.current_thread().name}


@pytest.mark.parametrize("threads", [1, 2])
def test_no_file_is_read_after_the_deadline(many: Path, threads: int) -> None:
    now = [0.0]

    def tick() -> None:
        now[0] += 1.0

    policy = ThreadRecordingPolicy([str(many)], on_read=tick, monotonic=lambda: now[0])
    ctx = ToolContext(
        policy=policy,
        clock=FixedClock(NOW),
        limits=replace(TOOL_LIMITS, read_threads=threads),
        deadline=5.0,
        monotonic=lambda: now[0],
    )
    with ctx:
        response = keyword_search(ctx, ["basil"])
    reads = sum(policy.reads.values())
    assert reads >= 5  # Files were read until the deadline...
    assert response.truncated
    # Reads in flight when the deadline passed may finish; none starts later.
    assert reads <= 5 + threads * 8
    assert not [t for t in threading.enumerate() if t.name.startswith("filedora-read")]
    assert sum(policy.reads.values()) == reads


def test_stopping_early_leaves_no_reader_threads(many: Path) -> None:
    ctx, policy = context(many, replace(TOOL_LIMITS, read_threads=2))
    with ctx:
        reader = ctx.read_texts(ctx.scan().entries, frozenset({"md", "txt"}))
        next(reader)
        reader.close()
    assert not [t for t in threading.enumerate() if t.name.startswith("filedora-read")]
    assert sum(policy.reads.values()) <= 1 + 2 * 8


@pytest.mark.parametrize(("threads", "most"), [(1, 5), (2, 5 + 2 * 8)])
def test_the_reader_itself_stops_at_the_deadline(many: Path, threads: int, most: int) -> None:
    now = [0.0]

    def tick() -> None:
        now[0] += 1.0

    policy = ThreadRecordingPolicy([str(many)], on_read=tick, monotonic=lambda: now[0])
    ctx = ToolContext(
        policy=policy,
        clock=FixedClock(NOW),
        limits=replace(TOOL_LIMITS, read_threads=threads),
        deadline=5.0,
        monotonic=lambda: now[0],
    )
    with ctx:
        given = list(ctx.read_texts(ctx.scan().entries, frozenset({"md", "txt"})))
    assert 5 <= sum(policy.reads.values()) <= most  # Read until the deadline, then stopped.
    assert len(given) < len(ctx.scan().entries)
