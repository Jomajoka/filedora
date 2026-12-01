"""What the model is offered, and what is recorded about a run, carries no paths or free text.
Safety tests: never weaken, skip or delete them.

The model refers to files only by IDs that last for one run. Trace events (shown by
``--verbose``) must not be able to hold search terms, paths or file text, so they have no free
text fields at all.
"""

from typing import Any, Literal, get_args, get_origin

import pytest

from filedora.tools.schemas import TOOL_ARGS, TOOL_SPECS, FinishArgs, ReadFileArgs, parse_args
from filedora.types import ToolError, ToolName, TraceEvent

PATH_LIKE_NAMES = {"path", "paths", "folder", "folders", "root", "directory", "dir", "file"}
PATH_VALUES = ["C:/Users/example/secret.txt", "/etc/passwd", "../f1", "f1/../f2", "f1 ", "F1"]


def test_no_tool_takes_a_path_argument() -> None:
    for spec in TOOL_SPECS:
        properties = set(spec.parameters["properties"])
        assert not properties & PATH_LIKE_NAMES, spec.name
        assert spec.parameters["additionalProperties"] is False, spec.name


def test_file_id_arguments_only_accept_run_ids() -> None:
    read_id = TOOL_SPECS[[s.name for s in TOOL_SPECS].index("read_file")]
    assert read_id.parameters["properties"]["file_id"]["pattern"] == r"^f[1-9][0-9]{0,8}$"

    for value in PATH_VALUES:
        assert isinstance(parse_args(ReadFileArgs, {"file_id": value}), ToolError), value
        assert isinstance(parse_args(FinishArgs, {"file_ids": [value]}), ToolError), value


VALID_ARGS: dict[ToolName, dict[str, Any]] = {
    "search_files": {"name_terms": ["notes"]},
    "search_text": {"terms": ["notes"]},
    "read_file": {"file_id": "f1"},
    "finish": {"file_ids": ["f1"]},
}


@pytest.mark.parametrize("name", list(TOOL_ARGS))
def test_unknown_arguments_are_refused_by_every_tool(name: ToolName) -> None:
    valid = VALID_ARGS[name]
    assert not isinstance(parse_args(TOOL_ARGS[name], valid), ToolError)
    assert isinstance(parse_args(TOOL_ARGS[name], {**valid, "path": "C:/secret"}), ToolError)


def _holds_free_text(annotation: Any) -> bool:
    if annotation is str:
        return True
    if get_origin(annotation) is Literal:
        return False
    return any(_holds_free_text(arg) for arg in get_args(annotation))


def test_trace_events_have_no_free_text_fields() -> None:
    # Adding a field means checking it here first: verbose output must stay content-free.
    assert set(TraceEvent.model_fields) == {
        "step",
        "tool",
        "argument_count",
        "status",
        "duration_ms",
    }
    for name, field in TraceEvent.model_fields.items():
        assert not _holds_free_text(field.annotation), name


def test_trace_event_refuses_a_model_written_tool_name() -> None:
    with pytest.raises(ValueError):
        TraceEvent(
            step=1,
            tool="C:/Users/example/secret.txt",  # type: ignore[arg-type]
            argument_count=0,
            status="invalid_output",
            duration_ms=0,
        )
