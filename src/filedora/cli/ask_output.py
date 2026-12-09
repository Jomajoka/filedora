"""How ``filedora ask`` shows its results, its ``--verbose`` trace and its exit code.

The JSON shape is a public interface. Adding a field keeps the ``schema_version``; removing
or renaming a field, or changing its type or meaning, needs a new one. As with
``filedora search``, JSON is written with ``ensure_ascii=True`` and text output passes
everything from files or the model through :func:`sanitize`. The model's note is always
labelled as written by the model.

The trace shows tool names, argument counts, statuses and timings only: never the question,
search terms, paths, file text or anything the model wrote.
"""

import json
from typing import Any

from filedora.cli import search_output
from filedora.cli.exit_codes import ExitCode
from filedora.cli.sanitize import sanitize
from filedora.engine.limits import AGENT_LIMITS
from filedora.engine.service import AskResult
from filedora.types import AgentResult, AgentStats, AgentStatus, TraceEvent

JSON_SCHEMA_VERSION = 1

_FALLBACK = "or try: filedora search"
_STOPPED: dict[AgentStatus, str] = {
    "step_limit": (
        f"the model did not finish within {AGENT_LIMITS.max_turns} steps. "
        f"Try a more specific question, {_FALLBACK}"
    ),
    "timeout": f"the model did not finish in time. Try again, {_FALLBACK}",
    "invalid_model_output": (
        f"the model did not give a valid answer. Try again or choose another model, {_FALLBACK}"
    ),
    "model_error": "the model stopped answering. Check that Ollama is still running.",
}


def exit_code(result: AgentResult) -> ExitCode:
    if result.status in ("ok", "no_matches"):
        return ExitCode.OK
    if result.status == "model_error":
        return ExitCode.MODEL_UNAVAILABLE
    return ExitCode.AGENT_STOPPED


def problem(result: AgentResult) -> str | None:
    """Why the run gave no answer, for stderr; ``None`` when it answered."""
    return _STOPPED.get(result.status)


def is_incomplete(result: AgentResult) -> bool:
    return bool(result.warnings)


def to_json(answer: AskResult) -> str:
    result = answer.result
    data: dict[str, Any] = {
        "schema_version": JSON_SCHEMA_VERSION,
        "status": result.status,
        "model": {"name": answer.model.name, "digest": answer.model.digest},
        "hits": [search_output.hit_json(hit) for hit in result.hits],
        "note_from_model": result.note,
        "incomplete": is_incomplete(result),
        "warnings": list(result.warnings),
        "skipped_counts": dict(result.skipped_counts),
        "stats": result.stats.model_dump(mode="json"),
    }
    return json.dumps(data, ensure_ascii=True, indent=2)


def to_text(result: AgentResult) -> list[str]:
    """The answer as text. Only for runs that answered (``ok`` or ``no_matches``)."""
    count = len(result.hits)
    lines = [f"Found {_plural(count, 'file')}:" if count else "No matching files found."]
    for hit in result.hits:
        lines.extend(search_output.hit_lines(hit))
    if result.note:
        lines.extend(["", f"Note from the model: {sanitize(result.note)}"])
    unavailable = ["some approved folders could not be searched"]
    lines.extend(
        search_output.notices(
            truncated="search_truncated" in result.warnings,
            skipped_counts=result.skipped_counts,
            unavailable=unavailable if "folders_unavailable" in result.warnings else [],
        )
    )
    return lines


def trace_line(event: TraceEvent) -> str:
    if event.tool is not None:
        step = f"{event.tool}, {_plural(event.argument_count, 'argument')}"
    elif event.status in ("model_error", "timeout"):
        step = "no reply"
    else:
        step = "no valid tool call"
    status = event.status.replace("_", " ")
    return f"step {event.step}: {step}, {status}, {round(event.duration_ms)} ms"


def stats_line(stats: AgentStats) -> str:
    parts = [
        _plural(stats.turns, "model request"),
        _plural(stats.tool_calls, "tool call"),
        _plural(stats.invalid_outputs, "invalid reply", "invalid replies"),
        _plural(stats.repairs_used, "repair"),
    ]
    return f"{', '.join(parts)}, {stats.duration_seconds:.1f} s"


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count} {singular if count == 1 else plural or singular + 's'}"
