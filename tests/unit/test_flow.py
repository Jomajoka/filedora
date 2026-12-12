"""The search flow (code searches, the model picks), driven by the scripted fake model."""

import json
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import monotonic as real_time
from typing import Any

import pytest

from filedora.clock import FixedClock
from filedora.engine.flow import _new_words, run_flow
from filedora.engine.limits import AGENT_LIMITS, MAX_CANDIDATES, TOOL_LIMITS
from filedora.models.base import Message, ModelError, ModelReply, ModelTimeout, ToolCall
from filedora.models.fake import FakeModelClient, FakeModelExhausted, Reply, tool_call_reply
from filedora.policy.access import FileEntry, FilePolicy
from filedora.tools.context import ToolLimits
from filedora.tools.schemas import PICK_TOOL_SPECS, SUGGEST_TOOL_SPECS
from filedora.types import AgentResult, TraceEvent
from tests.fixtures import make_tree, set_modified

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=IST)
QUESTION = "find my internship offer"


class FakeTime:
    """A monotonic clock that only moves when a test moves it."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def notes(tmp_path: Path) -> Path:
    root = make_tree(
        tmp_path / "Notes",
        {
            "internship.md": "Lantern workshop\nPlan a paper lantern internship.",
            "letter.md": "We are pleased to confirm your placement as an apprentice.",
            "budget-2026.md": "budget for November\nrent and food",
            "groceries.txt": "budget for groceries",
            "old-budget.md": "budget for the winter",
            ".hidden.md": "internship placement budget",
        },
    )
    set_modified(root / "internship.md", datetime(2026, 10, 15, tzinfo=IST))
    set_modified(root / "letter.md", datetime(2026, 11, 1, tzinfo=IST))
    set_modified(root / "budget-2026.md", datetime(2026, 11, 20, tzinfo=IST))
    set_modified(root / "groceries.txt", datetime(2026, 9, 1, tzinfo=IST))
    set_modified(root / "old-budget.md", datetime(2025, 12, 31, tzinfo=IST))
    return root.resolve()


class Run:
    """Runs the flow once against ``folders`` with scripted replies, keeping what happened."""

    def __init__(
        self,
        folders: list[Path],
        replies: list[Reply],
        *,
        question: str = QUESTION,
        tool_limits: ToolLimits = TOOL_LIMITS,
        max_candidates: int = MAX_CANDIDATES,
        policy: FilePolicy | None = None,
        monotonic: Callable[[], float] | None = None,
        **limit_changes: Any,
    ) -> None:
        self.time = monotonic or FakeTime()
        self.model = FakeModelClient(replies)
        self.trace: list[TraceEvent] = []
        self.result: AgentResult = run_flow(
            question,
            model=self.model,
            policy=policy or FilePolicy([str(f) for f in folders], monotonic=self.time),
            clock=FixedClock(NOW),
            limits=replace(AGENT_LIMITS, **limit_changes),
            tool_limits=tool_limits,
            max_candidates=max_candidates,
            monotonic=self.time,
            on_trace=self.trace.append,
        )

    def sent(self, request: int) -> tuple[Message, ...]:
        return self.model.calls[request].messages

    def shown(self, request: int) -> list[str]:
        """Names of the latest candidates the model had seen when it made ``request``."""
        return [c["file"]["name"] for c in candidates(self.sent(request))]


def candidates(messages: tuple[Message, ...]) -> list[dict[str, Any]]:
    for message in reversed(messages):
        if message.role in ("user", "tool") and '"candidates"' in message.content:
            shown: list[dict[str, Any]] = json.loads(message.content[message.content.index("{") :])[
                "candidates"
            ]
            return shown
    raise AssertionError("no candidates were sent")


def suggest(*words: str, **hints: Any) -> ModelReply:
    return tool_call_reply("suggest_words", {"words": list(words), **hints})


def search_again(*words: str) -> ModelReply:
    return tool_call_reply("search_again", {"words": list(words)})


def finish(*file_ids: str, note: str | None = None) -> ModelReply:
    arguments: dict[str, Any] = {"file_ids": list(file_ids)}
    if note is not None:
        arguments["note"] = note
    return tool_call_reply("finish", arguments)


def pick(*names: str) -> Callable[[tuple[Message, ...]], ModelReply]:
    """Finish with the IDs of the named candidates, as the model last saw them."""

    def choose(messages: tuple[Message, ...]) -> ModelReply:
        ids = {c["file"]["name"]: c["file"]["file_id"] for c in candidates(messages)}
        return finish(*(ids[name] for name in names))

    return choose


def error_code(message: Message) -> str:
    code: str = json.loads(message.content)["error"]["code"]
    return code


# The happy path


def test_suggested_words_find_what_the_question_words_miss(notes: Path) -> None:
    run = Run([notes], [suggest("placement", "apprentice"), pick("letter.md")])

    result = run.result
    assert result.status == "ok"
    assert [hit.file.name for hit in result.hits] == ["letter.md"]
    assert result.hits[0].file.path == str(notes / "letter.md")
    # Two suggested words beat one question word; the question's own match is still shown.
    assert run.shown(1) == ["letter.md", "internship.md"]
    assert (result.stats.turns, result.stats.tool_calls) == (2, 2)
    assert result.stats.invalid_outputs == 0
    assert result.warnings == ()
    assert result.skipped_counts == {"hidden": 1}


def test_each_step_gets_only_its_own_tools(notes: Path) -> None:
    run = Run([notes], [suggest("placement"), pick("letter.md")])

    assert run.model.calls[0].tools == SUGGEST_TOOL_SPECS
    assert run.model.calls[1].tools == PICK_TOOL_SPECS
    assert [m.role for m in run.sent(1)] == ["system", "user", "user"]
    assert run.sent(1)[1].content == QUESTION


def test_trace_has_one_event_per_model_request(notes: Path) -> None:
    run = Run([notes], [suggest("placement", "apprentice"), pick("letter.md")])

    assert [(e.step, e.tool, e.argument_count, e.status) for e in run.trace] == [
        (1, "suggest_words", 1, "ok"),
        (2, "finish", 1, "ok"),
    ]


def test_a_note_is_kept_and_an_empty_finish_means_no_matches(notes: Path) -> None:
    run = Run([notes], [suggest("placement"), finish(note="None of these is an offer.")])

    assert run.result.status == "no_matches"
    assert run.result.hits == ()
    assert run.result.note == "None of these is an offer."


# The search runs while the model thinks


def test_the_keyword_search_runs_during_the_first_model_call(notes: Path) -> None:
    model_started = threading.Event()
    search_started = threading.Event()
    seen: dict[str, bool] = {}

    class WatchedPolicy(FilePolicy):
        def read_text(self, entry: FileEntry, *, max_bytes: int) -> str:
            search_started.set()
            seen.setdefault("model call had started", model_started.wait(5))
            return super().read_text(entry, max_bytes=max_bytes)

    def slow_suggestion(_messages: tuple[Message, ...]) -> ModelReply:
        model_started.set()
        seen["search had started"] = search_started.wait(5)
        return suggest("placement")

    run = Run(
        [notes],
        [slow_suggestion, pick("letter.md")],
        policy=WatchedPolicy([str(notes)], monotonic=real_time),
        monotonic=real_time,
    )

    assert run.result.status == "ok"
    assert seen == {"model call had started": True, "search had started": True}


def test_the_run_ends_at_its_deadline_if_the_first_call_never_returns(notes: Path) -> None:
    release = threading.Event()

    def stuck(_messages: tuple[Message, ...]) -> ModelReply:
        release.wait(10)
        return suggest("placement")

    try:
        run = Run([notes], [stuck], run_timeout_seconds=0.3, monotonic=real_time)
    finally:
        release.set()

    assert run.result.status == "timeout"
    assert [(e.step, e.status) for e in run.trace] == [(1, "timeout")]


# The first call is optional


@pytest.mark.parametrize(
    ("failure", "status"),
    [(ModelError("down"), "model_error"), (ModelTimeout("slow"), "timeout")],
)
def test_the_flow_goes_on_without_the_first_call(
    notes: Path, failure: ModelError, status: str
) -> None:
    run = Run([notes], [failure, pick("internship.md")])

    assert run.result.status == "ok"
    assert [hit.file.name for hit in run.result.hits] == ["internship.md"]
    assert run.shown(1) == ["internship.md"]
    assert [(e.step, e.tool, e.status) for e in run.trace] == [
        (1, None, status),
        (2, "finish", "ok"),
    ]


@pytest.mark.parametrize(
    "reply",
    [
        ModelReply(content="placement, apprentice"),
        finish(),
        suggest(),
        tool_call_reply("suggest_words", {"words": ["placement"], "path": "C:/secret"}),
        tool_call_reply("suggest_words", "not json"),
        ModelReply(
            tool_calls=(
                ToolCall(name="suggest_words", arguments={"words": ["placement"]}),
                ToolCall(name="suggest_words", arguments={"words": ["apprentice"]}),
            )
        ),
    ],
)
def test_an_invalid_suggestion_is_skipped_not_repaired(notes: Path, reply: ModelReply) -> None:
    run = Run([notes], [reply, pick("internship.md")])

    assert run.result.status == "ok"
    assert run.shown(1) == ["internship.md"]
    assert len(run.model.calls) == 2
    assert run.result.stats.invalid_outputs == 1
    assert run.result.stats.repairs_used == 0
    assert run.trace[0].status == "invalid_output"


def test_suggestions_that_add_nothing_do_not_search_again(notes: Path) -> None:
    run = Run([notes], [suggest("Internship", "the", "  "), pick("internship.md")])

    assert run.result.status == "ok"
    assert run.shown(1) == ["internship.md"]


def test_new_words_drops_repeats_and_stop_words() -> None:
    suggested = ["Placement", "placement", "the", " apprentice ", "OFFER", "my"]
    assert _new_words(suggested, ["internship", "offer"]) == ["Placement", "apprentice"]


# Ranking the candidates


def test_suggested_dates_move_fitting_files_first_without_dropping_others(notes: Path) -> None:
    hints = {"modified_from": "2025-12-01", "modified_to": "2025-12-31"}
    run = Run([notes], [suggest("spending", **hints), finish()], question="where is my budget")

    assert run.shown(1) == ["old-budget.md", "budget-2026.md", "groceries.txt"]


def test_suggested_types_move_fitting_files_first(notes: Path) -> None:
    run = Run([notes], [suggest("spending", extensions=["txt"]), finish()], question="my budget")

    assert run.shown(1) == ["groceries.txt", "old-budget.md", "budget-2026.md"]


def test_without_hints_the_keyword_order_is_kept(notes: Path) -> None:
    run = Run([notes], [suggest("spending"), finish()], question="my budget")

    # Both budget files match in name and text; the shorter text ranks higher (BM25).
    assert run.shown(1) == ["old-budget.md", "budget-2026.md", "groceries.txt"]


def test_only_the_top_candidates_are_shown_and_only_they_can_be_chosen(notes: Path) -> None:
    def unshown(messages: tuple[Message, ...]) -> ModelReply:
        shown = {c["file"]["file_id"] for c in candidates(messages)}
        return finish(next(f"f{n}" for n in range(1, 10) if f"f{n}" not in shown))

    run = Run(
        [notes],
        [suggest("spending"), unshown, finish()],
        question="my budget",
        max_candidates=1,
    )

    assert run.shown(1) == ["old-budget.md"]
    assert run.result.status == "no_matches"
    assert run.result.stats.invalid_outputs == 1
    assert error_code(run.sent(2)[-1]) == "unknown_file_id"


def test_no_question_words_still_asks_the_model(notes: Path) -> None:
    run = Run([notes], [suggest("placement"), pick("letter.md")], question="where is it")

    assert run.result.status == "ok"
    assert run.shown(1) == ["letter.md"]


# The one retry


def test_search_again_shows_new_candidates_once(notes: Path) -> None:
    run = Run(
        [notes],
        [
            ModelError("down"),
            search_again("placement"),
            search_again("apprentice"),
            pick("letter.md"),
        ],
    )

    result = run.result
    assert result.status == "ok"
    assert [hit.file.name for hit in result.hits] == ["letter.md"]
    assert run.shown(1) == ["internship.md"]
    # One word each; internship.md has its word in both name and text.
    assert run.shown(2) == ["internship.md", "letter.md"]
    retry = run.sent(2)[-1]
    assert (retry.role, retry.tool_name) == ("tool", "search_again")
    assert error_code(run.sent(3)[-1]) == "repeated_call"
    assert (result.stats.invalid_outputs, result.stats.repairs_used) == (1, 1)
    assert [(e.step, e.tool, e.status) for e in run.trace] == [
        (1, None, "model_error"),
        (2, "search_again", "ok"),
        (3, "search_again", "invalid_output"),
        (4, "finish", "ok"),
    ]


def test_search_again_can_still_choose_earlier_candidates(notes: Path) -> None:
    run = Run(
        [notes],
        [suggest("lantern"), search_again("budget"), pick("internship.md")],
    )

    assert run.result.status == "ok"
    assert [hit.file.name for hit in run.result.hits] == ["internship.md"]


# Invalid replies and limits


@pytest.mark.parametrize(
    "reply",
    [
        ModelReply(content="letter.md"),
        tool_call_reply("read_file", {"file_id": "f1"}),
        tool_call_reply("suggest_words", {"words": ["placement"]}),
        tool_call_reply("finish", {"file_ids": ["C:/Notes/letter.md"]}),
        ModelReply(
            tool_calls=(
                ToolCall(name="finish", arguments={"file_ids": []}),
                ToolCall(name="finish", arguments={"file_ids": []}),
            )
        ),
    ],
)
def test_invalid_picks_are_repaired(notes: Path, reply: ModelReply) -> None:
    run = Run([notes], [suggest("placement"), reply, pick("letter.md")])

    assert run.result.status == "ok"
    assert (run.result.stats.invalid_outputs, run.result.stats.repairs_used) == (1, 1)


def test_too_many_invalid_picks_end_the_run(notes: Path) -> None:
    text = ModelReply(content="no tools")
    run = Run([notes], [suggest("placement"), text, text, text], max_repairs=2)

    assert run.result.status == "invalid_model_output"
    assert run.result.hits == ()
    assert run.result.stats.turns == 4


def test_the_turn_limit_counts_the_first_call(notes: Path) -> None:
    run = Run([notes], [suggest("placement"), search_again("lantern")], max_turns=2)

    assert run.result.status == "step_limit"
    assert run.result.stats.turns == 2


@pytest.mark.parametrize(
    ("failure", "status"),
    [(ModelError("down"), "model_error"), (ModelTimeout("slow"), "timeout")],
)
def test_a_failed_pick_ends_the_run(notes: Path, failure: ModelError, status: str) -> None:
    run = Run([notes], [suggest("placement"), failure])

    assert run.result.status == status
    assert run.result.hits == ()
    assert run.trace[-1].status == status


def test_running_out_of_time_before_the_pick(notes: Path) -> None:
    time = FakeTime()

    def slow(_messages: tuple[Message, ...]) -> ModelReply:
        time.now += 301
        return suggest("placement")

    run = Run([notes], [slow], monotonic=time)

    assert run.result.status == "timeout"
    assert len(run.model.calls) == 1


def test_unexpected_errors_in_the_first_call_are_not_hidden(notes: Path) -> None:
    # A bug is not a model failure: the flow must not go on as if the model were down.
    with pytest.raises(RuntimeError, match="a bug"):
        Run([notes], [RuntimeError("a bug"), pick("internship.md")])


def test_unexpected_errors_in_the_pick_are_not_hidden(notes: Path) -> None:
    with pytest.raises(FakeModelExhausted):
        Run([notes], [suggest("placement")])


# What the run reports


def test_skipped_files_and_unavailable_folders_are_reported(notes: Path, tmp_path: Path) -> None:
    (notes / "huge.md").write_text("internship " * 10, encoding="utf-8")
    small = replace(TOOL_LIMITS, max_file_bytes=80)
    missing = tmp_path / "gone"
    run = Run([notes, missing], [suggest("placement"), pick("letter.md")], tool_limits=small)

    assert run.result.status == "ok"
    assert run.result.skipped_counts == {"hidden": 1, "too_large": 1}
    assert run.result.warnings == ("files_missed", "folders_unavailable")
