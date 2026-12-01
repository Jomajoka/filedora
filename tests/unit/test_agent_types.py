"""Agent results and trace events: their rules are checked when they are built."""

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from pydantic import ValidationError

from filedora.engine import limits
from filedora.tools.schemas import MAX_NOTE_CHARS
from filedora.types import AgentResult, AgentStats, FileRecord, SearchHit, TraceEvent

HIT = SearchHit(
    file=FileRecord(
        file_id="f1",
        path="/dummy/Notes/budget.md",
        name="budget.md",
        extension="md",
        size_bytes=10,
        modified_at=datetime(2026, 11, 1, tzinfo=timezone(timedelta(hours=5, minutes=30))),
    ),
    matched_on=("text",),
)
STATS = AgentStats(turns=2, tool_calls=2, invalid_outputs=0, repairs_used=0, duration_seconds=1.5)


def test_ok_result_with_hits() -> None:
    result = AgentResult(status="ok", hits=(HIT,), note="Best match first.", stats=STATS)

    assert result.hits == (HIT,)
    assert result.warnings == ()
    assert result.skipped_counts == {}


def test_ok_needs_at_least_one_hit() -> None:
    with pytest.raises(ValidationError):
        AgentResult(status="ok", stats=STATS)


@pytest.mark.parametrize(
    "status", ["no_matches", "step_limit", "timeout", "invalid_model_output", "model_error"]
)
def test_other_statuses_have_no_hits(status: Any) -> None:
    assert AgentResult(status=status, stats=STATS).hits == ()
    with pytest.raises(ValidationError):
        AgentResult(status=status, hits=(HIT,), stats=STATS)


@pytest.mark.parametrize(
    "fields",
    [
        {"status": "done"},
        {"status": "no_matches", "warnings": ("something_else",)},
        {"status": "no_matches", "note": "x" * (MAX_NOTE_CHARS + 1)},
        {"status": "no_matches", "extra": 1},
    ],
)
def test_bad_results_are_refused(fields: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        AgentResult.model_validate({"stats": STATS, **fields})


def test_stats_cannot_be_negative() -> None:
    with pytest.raises(ValidationError):
        AgentStats(turns=-1, tool_calls=0, invalid_outputs=0, repairs_used=0, duration_seconds=0)


def test_trace_event() -> None:
    event = TraceEvent(step=1, tool="search_text", argument_count=2, status="ok", duration_ms=12.5)
    assert event.tool == "search_text"
    assert TraceEvent(step=2, tool=None, argument_count=0, status="invalid_output", duration_ms=0)


@pytest.mark.parametrize(
    "fields",
    [
        {"step": 0},
        {"argument_count": -1},
        {"duration_ms": -1},
        {"status": "fine"},
        {"tool": "delete_file"},
    ],
)
def test_bad_trace_events_are_refused(fields: dict[str, Any]) -> None:
    valid = {"step": 1, "tool": "finish", "argument_count": 1, "status": "ok", "duration_ms": 0}
    with pytest.raises(ValidationError):
        TraceEvent.model_validate({**valid, **fields})


def test_harness_limits_match_the_design() -> None:
    assert limits.MAX_TURNS == 6
    assert limits.MAX_TOOL_CALLS_PER_TURN == 1
    assert limits.MAX_REPAIRS == 2
    assert limits.MODEL_REQUEST_TIMEOUT_SECONDS == 120
    assert limits.RUN_TIMEOUT_SECONDS == 300
