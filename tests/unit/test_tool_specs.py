"""``finish`` arguments, and the tool descriptions the model is given."""

from typing import Any

import pytest

from filedora.engine.limits import MAX_RESULTS
from filedora.tools.schemas import (
    MAX_FINISH_IDS,
    MAX_NOTE_CHARS,
    TOOL_ARGS,
    TOOL_SPECS,
    FinishArgs,
    parse_args,
)
from filedora.types import ToolError


def test_valid_finish() -> None:
    args = parse_args(FinishArgs, {"file_ids": ["f2", "f1"], "note": "Newest first."})
    assert isinstance(args, FinishArgs)
    assert args.file_ids == ["f2", "f1"]
    assert args.note == "Newest first."


def test_finish_with_no_files_and_no_note() -> None:
    args = parse_args(FinishArgs, {"file_ids": []})
    assert isinstance(args, FinishArgs)
    assert args.file_ids == []
    assert args.note is None


@pytest.mark.parametrize(
    "raw",
    [
        {},
        {"note": "nothing found"},
        {"file_ids": "f1"},
        {"file_ids": [1]},
        {"file_ids": ["f1", "f1"]},
        {"file_ids": [f"f{i}" for i in range(1, MAX_FINISH_IDS + 2)]},
        {"file_ids": ["f1"], "note": "x" * (MAX_NOTE_CHARS + 1)},
        {"file_ids": ["f1"], "note": 5},
        {"file_ids": ["f1"], "reason": "extra"},
    ],
)
def test_bad_finish_arguments_are_refused(raw: dict[str, Any]) -> None:
    result = parse_args(FinishArgs, raw)
    assert isinstance(result, ToolError), result
    assert result.code == "invalid_arguments"


def test_finish_accepts_the_most_ids_and_the_longest_note() -> None:
    raw = {
        "file_ids": [f"f{i}" for i in range(1, MAX_FINISH_IDS + 1)],
        "note": "x" * MAX_NOTE_CHARS,
    }
    assert isinstance(parse_args(FinishArgs, raw), FinishArgs)


def test_the_model_is_offered_exactly_four_tools() -> None:
    assert [spec.name for spec in TOOL_SPECS] == [
        "search_files",
        "search_text",
        "read_file",
        "finish",
    ]
    assert list(TOOL_ARGS) == [spec.name for spec in TOOL_SPECS]


@pytest.mark.parametrize("spec", TOOL_SPECS, ids=lambda spec: spec.name)
def test_tool_descriptions_match_the_argument_rules(spec: Any) -> None:
    schema = spec.parameters
    model = TOOL_ARGS[spec.name]
    assert spec.description
    assert schema["type"] == "object"
    assert set(schema["properties"]) == set(model.model_fields)
    required = {name for name, field in model.model_fields.items() if field.is_required()}
    assert set(schema.get("required", [])) == required
    for name, prop in schema["properties"].items():
        assert prop.get("description"), f"{spec.name}.{name} needs a description"


def _walk(node: Any) -> list[dict[str, Any]]:
    if isinstance(node, list):
        return [d for item in node for d in _walk(item)]
    if isinstance(node, dict):
        return [node, *(d for value in node.values() for d in _walk(value))]
    return []


@pytest.mark.parametrize("spec", TOOL_SPECS, ids=lambda spec: spec.name)
def test_tool_descriptions_are_kept_simple_for_small_models(spec: Any) -> None:
    for node in _walk(spec.parameters):
        assert not isinstance(node.get("title"), str), node
        assert "anyOf" not in node, node
        assert node.get("type") != "null", node
        assert "$ref" not in node and "$defs" not in node, node


def test_required_arguments() -> None:
    required = {spec.name: spec.parameters.get("required", []) for spec in TOOL_SPECS}
    assert required == {
        "search_files": [],
        "search_text": ["terms"],
        "read_file": ["file_id"],
        "finish": ["file_ids"],
    }


def test_finish_returns_at_most_one_search_worth_of_files() -> None:
    assert MAX_FINISH_IDS == MAX_RESULTS
