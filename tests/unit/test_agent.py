"""The agent loop, driven by the scripted fake model: every stop status and invalid reply."""

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from filedora.clock import FixedClock
from filedora.engine.agent import run_agent
from filedora.engine.limits import AGENT_LIMITS, TOOL_LIMITS
from filedora.models.base import Message, ModelError, ModelReply, ModelTimeout, ToolCall
from filedora.models.fake import FakeModelClient, Reply, tool_call_reply
from filedora.policy.access import FilePolicy
from filedora.tools.context import ToolLimits
from filedora.tools.schemas import TOOL_SPECS
from filedora.types import AgentResult, TraceEvent
from tests.fixtures import make_tree, set_modified

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=IST)
QUESTION = "find my budget notes"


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
            "budget-2026.md": "budget for November\nrent and food budget",
            "internship.md": "internship notes and a budget",
            "todo.txt": "groceries",
            ".hidden.md": "budget",
        },
    )
    set_modified(root / "budget-2026.md", datetime(2026, 11, 20, tzinfo=IST))
    set_modified(root / "internship.md", datetime(2026, 10, 15, tzinfo=IST))
    set_modified(root / "todo.txt", datetime(2026, 11, 1, tzinfo=IST))
    return root.resolve()


class Run:
    """Runs the agent once against ``folders`` with scripted replies, keeping what happened."""

    def __init__(
        self,
        folders: list[Path],
        replies: list[Reply],
        *,
        tool_limits: ToolLimits = TOOL_LIMITS,
        time: FakeTime | None = None,
        **limit_changes: Any,
    ) -> None:
        self.time = time or FakeTime()
        self.model = FakeModelClient(replies)
        self.trace: list[TraceEvent] = []
        policy = FilePolicy([str(f) for f in folders], monotonic=self.time)
        self.result: AgentResult = run_agent(
            QUESTION,
            model=self.model,
            policy=policy,
            clock=FixedClock(NOW),
            limits=replace(AGENT_LIMITS, **limit_changes),
            tool_limits=tool_limits,
            monotonic=self.time,
            on_trace=self.trace.append,
        )

    def sent(self, request: int) -> tuple[Message, ...]:
        return self.model.calls[request].messages


def search_text(*terms: str) -> ModelReply:
    return tool_call_reply("search_text", {"terms": list(terms)})


def finish(*file_ids: str, note: str | None = None) -> ModelReply:
    arguments: dict[str, Any] = {"file_ids": list(file_ids)}
    if note is not None:
        arguments["note"] = note
    return tool_call_reply("finish", arguments)


def error_code(message: Message) -> str:
    code: str = json.loads(message.content)["error"]["code"]
    return code


def after(seconds: float, time: FakeTime, reply: ModelReply) -> Callable[[Any], ModelReply]:
    """A reply that takes ``seconds`` to arrive."""

    def slow(_messages: Any) -> ModelReply:
        time.now += seconds
        return reply

    return slow


# Stop statuses


def test_ok_returns_hits_from_the_engines_records(notes: Path) -> None:
    run = Run([notes], [search_text("budget"), finish("f2", "f1", note="Newest second.")])

    result = run.result
    assert result.status == "ok"
    assert [hit.file.name for hit in result.hits] == ["internship.md", "budget-2026.md"]
    assert result.hits[1].file.path == str(notes / "budget-2026.md")
    assert result.hits[1].snippets
    assert result.note == "Newest second."
    assert result.stats.turns == 2
    assert result.stats.tool_calls == 2
    assert result.stats.invalid_outputs == 0
    assert result.stats.repairs_used == 0


def test_empty_finish_is_no_matches(notes: Path) -> None:
    run = Run([notes], [search_text("passport"), finish()])

    assert run.result.status == "no_matches"
    assert run.result.hits == ()


def test_step_limit_after_six_requests(notes: Path) -> None:
    replies: list[Reply] = [search_text(f"word{i}") for i in range(6)]
    run = Run([notes], replies)

    assert run.result.status == "step_limit"
    assert run.result.hits == ()
    assert run.result.stats.turns == 6
    assert len(run.model.calls) == 6


def test_run_timeout_ends_the_run(notes: Path) -> None:
    time = FakeTime()
    run = Run(
        [notes],
        [after(250, time, search_text("budget")), after(60, time, search_text("rent"))],
        time=time,
    )

    assert run.result.status == "timeout"
    assert run.result.hits == ()
    assert [call.timeout for call in run.model.calls] == [120, 50]


def test_model_timeout_ends_the_run(notes: Path) -> None:
    run = Run([notes], [search_text("budget"), ModelTimeout("no answer")])

    assert run.result.status == "timeout"
    assert run.result.stats.turns == 2
    assert run.trace[-1].status == "timeout"


def test_model_error_ends_the_run(notes: Path) -> None:
    run = Run([notes], [ModelError("server error")])

    assert run.result.status == "model_error"
    assert run.result.stats.turns == 1
    assert run.trace[-1].status == "model_error"


# Invalid replies


BAD_REPLIES: dict[str, tuple[ModelReply, str]] = {
    "plain text": (ModelReply(content="It is probably budget-2026.md."), "invalid_reply"),
    "two calls": (
        ModelReply(
            tool_calls=(
                ToolCall(name="search_text", arguments={"terms": ["budget"]}),
                ToolCall(name="search_text", arguments={"terms": ["rent"]}),
            )
        ),
        "invalid_reply",
    ),
    "unknown tool": (tool_call_reply("delete_file", {"file_id": "f1"}), "unknown_tool"),
    "broken JSON": (tool_call_reply("search_text", '{"terms": ["budget"'), "invalid_arguments"),
    "arguments not an object": (tool_call_reply("search_text", ["budget"]), "invalid_arguments"),
    "extra argument": (
        tool_call_reply("search_text", {"terms": ["budget"], "path": "C:/x"}),
        "invalid_arguments",
    ),
    "wrong type": (tool_call_reply("search_text", {"terms": "budget"}), "invalid_arguments"),
    "finish with an unseen ID": (finish("f7"), "unknown_file_id"),
    "finish with a repeated ID": (
        tool_call_reply("finish", {"file_ids": ["f1", "f1"]}),
        "invalid_arguments",
    ),
    "finish with a path": (
        tool_call_reply("finish", {"file_ids": ["C:/Notes/budget-2026.md"]}),
        "invalid_arguments",
    ),
}


@pytest.mark.parametrize("bad", BAD_REPLIES.values(), ids=list(BAD_REPLIES))
def test_invalid_reply_uses_a_repair_and_the_model_is_told(
    notes: Path, bad: tuple[ModelReply, str]
) -> None:
    reply, code = bad
    run = Run([notes], [reply, finish()])

    assert run.result.status == "no_matches"
    assert run.result.stats.invalid_outputs == 1
    assert run.result.stats.repairs_used == 1
    assert run.result.stats.turns == 2
    assert error_code(run.sent(1)[-1]) == code
    assert run.trace[0].status == "invalid_output"


def test_three_invalid_replies_end_the_run(notes: Path) -> None:
    bad = ModelReply(content="no tools today")
    run = Run([notes], [bad, bad, bad])

    assert run.result.status == "invalid_model_output"
    assert run.result.hits == ()
    assert run.result.stats.invalid_outputs == 3
    assert run.result.stats.repairs_used == 2
    assert run.result.stats.turns == 3


def test_repairs_count_toward_the_turn_limit(notes: Path) -> None:
    bad = ModelReply(content="hmm")
    replies: list[Reply] = [bad, bad, *(search_text(f"word{i}") for i in range(4))]
    run = Run([notes], replies)

    assert run.result.status == "step_limit"
    assert run.result.stats.turns == 6
    assert run.result.stats.repairs_used == 2


def test_repeated_call_is_refused_without_using_a_repair(notes: Path) -> None:
    again = tool_call_reply("search_text", {"terms": ["budget"], "extensions": None})
    run = Run([notes], [search_text("budget"), again, finish("f1")])

    assert run.result.status == "ok"
    assert error_code(run.sent(2)[-1]) == "repeated_call"
    assert run.result.stats.repairs_used == 0
    assert run.result.stats.invalid_outputs == 0
    assert run.result.stats.tool_calls == 2
    assert [event.status for event in run.trace] == ["ok", "repeated_call", "ok"]


def test_tool_error_is_reported_without_using_a_repair(notes: Path) -> None:
    run = Run([notes], [tool_call_reply("read_file", {"file_id": "f9"}), finish()])

    assert run.result.status == "no_matches"
    assert error_code(run.sent(1)[-1]) == "unknown_file_id"
    assert run.result.stats.repairs_used == 0
    assert run.trace[0].status == "tool_error"


def test_arguments_sent_as_json_text_are_accepted(notes: Path) -> None:
    run = Run([notes], [tool_call_reply("search_text", '{"terms": ["budget"]}'), finish("f1")])

    assert run.result.status == "ok"
    assert run.result.hits[0].file.name == "budget-2026.md"


# What the model is sent


def test_first_request_has_the_prompt_question_and_tools(notes: Path) -> None:
    run = Run([notes], [finish()])

    system, question = run.sent(0)
    assert system.role == "system"
    assert "2026-11-29" in system.content
    assert question == Message(role="user", content=QUESTION)
    assert run.model.calls[0].tools == TOOL_SPECS
    assert run.model.calls[0].timeout == 120


def test_tool_results_come_back_as_tool_messages(notes: Path) -> None:
    run = Run(
        [notes],
        [search_text("budget"), tool_call_reply("read_file", {"file_id": "f1"}), finish("f1")],
    )

    assistant, result = run.sent(1)[-2:]
    assert assistant.role == "assistant"
    assert assistant.tool_calls[0].name == "search_text"
    assert result.role == "tool"
    assert result.tool_name == "search_text"
    assert json.loads(result.content)["hits"][0]["file"]["file_id"] == "f1"

    read = run.sent(2)[-1]
    assert read.tool_name == "read_file"
    assert "rent and food budget" in json.loads(read.content)["text"]


def test_hits_use_the_latest_search_result_for_each_file(notes: Path) -> None:
    by_name = tool_call_reply("search_files", {"name_terms": ["budget"]})
    run = Run([notes], [by_name, search_text("rent"), finish("f1")])

    (hit,) = run.result.hits
    assert hit.file.name == "budget-2026.md"
    assert hit.matched_on == ("text",)
    assert hit.snippets


# Warnings and skipped files


def test_safety_skips_are_counted_without_a_warning(notes: Path) -> None:
    run = Run([notes], [search_text("budget"), search_text("rent"), finish("f1")])

    assert run.result.skipped_counts == {"hidden": 1}
    assert run.result.warnings == ()


def test_truncated_search_is_a_warning(notes: Path) -> None:
    limits = replace(TOOL_LIMITS, max_results=1)
    run = Run([notes], [search_text("budget"), finish("f1")], tool_limits=limits)

    assert run.result.warnings == ("search_truncated",)


def test_missed_files_are_a_warning(notes: Path) -> None:
    (notes / "binary.txt").write_bytes(b"budget\x00")
    run = Run([notes], [search_text("budget"), finish("f1")])

    assert run.result.warnings == ("files_missed",)
    assert run.result.skipped_counts == {"hidden": 1, "not_text": 1}


def test_unavailable_folder_is_a_warning(notes: Path, tmp_path: Path) -> None:
    run = Run([notes, tmp_path / "gone"], [finish()])

    assert run.result.warnings == ("folders_unavailable",)


# Trace


def test_one_trace_event_per_request(notes: Path) -> None:
    replies: list[Reply] = [
        search_text("budget"),
        tool_call_reply("delete_file", {}),
        tool_call_reply("search_text", {"terms": ["rent"], "limit": "5"}),
        finish("f1"),
    ]
    run = Run([notes], replies)

    assert [(e.step, e.tool, e.argument_count, e.status) for e in run.trace] == [
        (1, "search_text", 1, "ok"),
        (2, None, 0, "invalid_output"),
        (3, "search_text", 2, "invalid_output"),
        (4, "finish", 1, "ok"),
    ]
    assert all(event.duration_ms >= 0 for event in run.trace)
