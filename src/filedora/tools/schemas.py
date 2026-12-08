"""Arguments for the file tools. The model's arguments are untrusted, so they are strict.

Unknown arguments and wrong types are rejected (no ``"5"`` for ``5``). Terms are literal text,
matched case-insensitively. Dates are ``YYYY-MM-DD`` and inclusive.
"""

import re
from datetime import date
from typing import Annotated, Any, Final

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)

from filedora.types import MAX_NOTE_CHARS as MAX_NOTE_CHARS
from filedora.types import ToolError, ToolName, ToolSpec

MAX_TERMS = 10
MAX_TERM_CHARS = 100
MAX_EXTENSIONS = 10
MAX_FINISH_IDS = 20
"""Most files ``finish`` may return: the same as the results per search."""
TEXT_EXTENSIONS = frozenset({"txt", "md", "pdf"})
"""Files whose text is searched and read. PDF text comes from the PDF worker."""
"""The only file types whose contents are searched or read."""

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_EXTENSION = re.compile(r"[a-z0-9]{1,10}")
_MAX_ERROR_CHARS = 500


def _parse_date(value: object) -> date | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        raise ValueError("dates must be text in the form YYYY-MM-DD")
    return date.fromisoformat(value)


def _check_term(value: str) -> str:
    if not value.strip():
        raise ValueError("terms must not be empty")
    return value


def _normalize_extension(value: str) -> str:
    extension = value.removeprefix(".").lower()
    if not _EXTENSION.fullmatch(extension):
        raise ValueError("extensions are letters and digits, such as 'md' or 'txt'")
    return extension


OptionalDay = Annotated[date | None, BeforeValidator(_parse_date)]
Term = Annotated[str, Field(max_length=MAX_TERM_CHARS), AfterValidator(_check_term)]
Extension = Annotated[str, AfterValidator(_normalize_extension)]
FileId = Annotated[str, Field(pattern=r"^f[1-9][0-9]{0,8}$")]
"""An ID given out in this run, such as ``f3``. Never a path."""


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class _Filters(_Args):
    extensions: list[Extension] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_EXTENSIONS,
        description="Only files with these extensions, such as md or txt.",
    )
    modified_from: OptionalDay = Field(
        default=None, description="Earliest modified date, YYYY-MM-DD, inclusive, local time."
    )
    modified_to: OptionalDay = Field(
        default=None, description="Latest modified date, YYYY-MM-DD, inclusive, local time."
    )
    limit: int | None = Field(default=None, ge=1, description="Most results to return.")
    """Lowered to the engine's result limit when larger."""

    @model_validator(mode="after")
    def _dates_in_order(self) -> "_Filters":
        if self.modified_from and self.modified_to and self.modified_from > self.modified_to:
            raise ValueError("modified_from is after modified_to")
        return self


class SearchFilesArgs(_Filters):
    name_terms: list[Term] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_TERMS,
        description="Text that must appear in the file name. Every term must match.",
    )

    @model_validator(mode="after")
    def _needs_a_filter(self) -> "SearchFilesArgs":
        if not (self.name_terms or self.extensions or self.modified_from or self.modified_to):
            raise ValueError(
                "give at least one of name_terms, extensions, modified_from or modified_to"
            )
        return self


class SearchTextArgs(_Filters):
    terms: list[Term] = Field(
        min_length=1,
        max_length=MAX_TERMS,
        description="Text that must appear in the file. Every term must match.",
    )

    @model_validator(mode="after")
    def _text_extensions_only(self) -> "SearchTextArgs":
        if self.extensions and not set(self.extensions) <= TEXT_EXTENSIONS:
            raise ValueError("search_text only searches .txt, .md and .pdf files")
        return self


class ReadFileArgs(_Args):
    file_id: FileId = Field(description="A file ID from a search result, such as f3.")
    start_line: int = Field(default=1, ge=1, description="First line to read, from 1.")
    max_lines: int | None = Field(default=None, ge=1, description="How many lines to read.")
    """Lowered to the engine's line limit when larger."""


class FinishArgs(_Args):
    file_ids: list[FileId] = Field(
        max_length=MAX_FINISH_IDS,
        description="IDs of the files that answer the question, best first. Empty if none do.",
    )
    note: str | None = Field(
        default=None,
        max_length=MAX_NOTE_CHARS,
        description="Optional short explanation for the user.",
    )

    @model_validator(mode="after")
    def _no_repeats(self) -> "FinishArgs":
        if len(set(self.file_ids)) != len(self.file_ids):
            raise ValueError("each file ID may appear only once")
        return self


def parse_args[A: _Args](model: type[A], raw: Any) -> A | ToolError:
    """Validate the model's raw arguments, or explain the problem without echoing them."""
    try:
        return model.model_validate(raw)
    except ValidationError as e:
        problems = []
        for error in e.errors(include_input=False, include_url=False):
            where = ".".join(str(part) for part in error["loc"])
            problems.append(f"{where}: {error['msg']}" if where else error["msg"])
        message = "; ".join(problems)[:_MAX_ERROR_CHARS]
        return ToolError(code="invalid_arguments", message=message)


TOOL_ARGS: Final[dict[ToolName, type[_Args]]] = {
    "search_files": SearchFilesArgs,
    "search_text": SearchTextArgs,
    "read_file": ReadFileArgs,
    "finish": FinishArgs,
}
"""The only tools the model may call, and the arguments each accepts."""

_DESCRIPTIONS: Final[dict[ToolName, str]] = {
    "search_files": (
        "Find files in the approved folders by name, extension and modified date. Give at "
        "least one filter. Returns files, newest first."
    ),
    "search_text": (
        "Find .txt, .md and .pdf files whose text contains every term (literal, ignoring case). "
        "Returns files with matching lines, most matches first."
    ),
    "read_file": "Read lines from a .txt, .md or .pdf file, using its ID from a search result.",
    "finish": (
        "End the search. Give the IDs of the files that answer the question, best first, or "
        "an empty list if none do."
    ),
}


def _simplify(node: Any) -> Any:
    """Drop titles, null defaults and ``anyOf [..., null]`` that small models find confusing.

    Leaving out an optional argument means the same as null, so the simpler schema accepts
    everything the model should send.
    """
    if isinstance(node, list):
        return [_simplify(item) for item in node]
    if not isinstance(node, dict):
        return node
    node = {
        key: value
        for key, value in node.items()
        if not (key == "title" and isinstance(value, str))
        and not (key == "default" and value is None)
    }
    options = node.get("anyOf")
    if isinstance(options, list):
        non_null = [option for option in options if option != {"type": "null"}]
        if len(non_null) == 1:
            del node["anyOf"]
            node = {**non_null[0], **node}
    return {key: _simplify(value) for key, value in node.items()}


TOOL_SPECS: Final[tuple[ToolSpec, ...]] = tuple(
    ToolSpec(
        name=name,
        description=_DESCRIPTIONS[name],
        parameters=_simplify(model.model_json_schema()),
    )
    for name, model in TOOL_ARGS.items()
)
"""The tools as described to the model."""
