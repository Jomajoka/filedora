"""Tool arguments come from the model, so anything unexpected is refused with a clear error."""

from datetime import date
from typing import Any

import pytest

from filedora.tools.schemas import (
    ReadFileArgs,
    SearchFilesArgs,
    SearchTextArgs,
    parse_args,
)
from filedora.types import ToolError


def refused(model: Any, raw: Any) -> ToolError:
    result = parse_args(model, raw)
    assert isinstance(result, ToolError), result
    assert result.code == "invalid_arguments"
    return result


def test_valid_search_files_arguments() -> None:
    args = parse_args(
        SearchFilesArgs,
        {
            "name_terms": ["Internship"],
            "extensions": [".MD", "txt"],
            "modified_from": "2026-10-01",
            "modified_to": "2026-10-31",
            "limit": 5,
        },
    )
    assert isinstance(args, SearchFilesArgs)
    assert args.extensions == ["md", "txt"]
    assert args.modified_from == date(2026, 10, 1)
    assert args.name_terms == ["Internship"]


@pytest.mark.parametrize(
    "raw",
    [
        {},
        {"limit": 5},
        {"name_terms": []},
        {"name_terms": ["   "]},
        {"name_terms": ["x" * 101]},
        {"name_terms": ["a"] * 11},
        {"name_terms": "internship"},
        {"name_terms": ["notes"], "path": "C:/Windows"},
        {"name_terms": ["notes"], "limit": "5"},
        {"name_terms": ["notes"], "limit": 0},
        {"name_terms": ["notes"], "limit": True},
        {"extensions": ["../md"]},
        {"extensions": []},
        {"modified_from": "29/11/2026"},
        {"modified_from": "2026-11-29T10:00:00"},
        {"modified_from": "2026-02-30"},
        {"modified_from": 20261129},
        {"modified_from": "2026-11-02", "modified_to": "2026-11-01"},
    ],
)
def test_bad_search_files_arguments_are_refused(raw: dict[str, Any]) -> None:
    refused(SearchFilesArgs, raw)


@pytest.mark.parametrize("raw", [None, [], "name_terms", 5])
def test_arguments_must_be_an_object(raw: Any) -> None:
    refused(SearchFilesArgs, raw)


def test_search_text_needs_terms_and_only_text_extensions() -> None:
    refused(SearchTextArgs, {})
    refused(SearchTextArgs, {"terms": []})
    refused(SearchTextArgs, {"terms": ["budget"], "extensions": ["jpg"]})
    args = parse_args(SearchTextArgs, {"terms": ["budget"], "extensions": ["MD"]})
    assert isinstance(args, SearchTextArgs)
    assert args.extensions == ["md"]


@pytest.mark.parametrize(
    "raw",
    [
        {},
        {"file_id": "C:/Users/example/secret.txt"},
        {"file_id": "../f1"},
        {"file_id": "f0"},
        {"file_id": "f01"},
        {"file_id": 1},
        {"file_id": "f1", "start_line": 0},
        {"file_id": "f1", "max_lines": 0},
        {"file_id": "f1", "path": "secret.txt"},
    ],
)
def test_bad_read_file_arguments_are_refused(raw: dict[str, Any]) -> None:
    refused(ReadFileArgs, raw)


def test_error_message_does_not_echo_the_arguments() -> None:
    error = refused(SearchFilesArgs, {"name_terms": ["notes"], "secret_path": "C:/secret-value"})
    assert "secret_path" in error.message
    assert "C:/secret-value" not in error.message
