"""Arguments for the file tools. The model's arguments are untrusted, so they are strict.

Unknown arguments and wrong types are rejected (no ``"5"`` for ``5``). Terms are literal text,
matched case-insensitively. Dates are ``YYYY-MM-DD`` and inclusive.
"""

import re
from datetime import date
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)

from filedora.types import ToolError

MAX_TERMS = 10
MAX_TERM_CHARS = 100
MAX_EXTENSIONS = 10
TEXT_EXTENSIONS = frozenset({"txt", "md"})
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


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class _Filters(_Args):
    extensions: list[Extension] | None = Field(
        default=None, min_length=1, max_length=MAX_EXTENSIONS
    )
    modified_from: OptionalDay = None
    modified_to: OptionalDay = None
    limit: int | None = Field(default=None, ge=1)
    """Lowered to the engine's result limit when larger."""

    @model_validator(mode="after")
    def _dates_in_order(self) -> "_Filters":
        if self.modified_from and self.modified_to and self.modified_from > self.modified_to:
            raise ValueError("modified_from is after modified_to")
        return self


class SearchFilesArgs(_Filters):
    name_terms: list[Term] | None = Field(default=None, min_length=1, max_length=MAX_TERMS)

    @model_validator(mode="after")
    def _needs_a_filter(self) -> "SearchFilesArgs":
        if not (self.name_terms or self.extensions or self.modified_from or self.modified_to):
            raise ValueError(
                "give at least one of name_terms, extensions, modified_from or modified_to"
            )
        return self


class SearchTextArgs(_Filters):
    terms: list[Term] = Field(min_length=1, max_length=MAX_TERMS)

    @model_validator(mode="after")
    def _text_extensions_only(self) -> "SearchTextArgs":
        if self.extensions and not set(self.extensions) <= TEXT_EXTENSIONS:
            raise ValueError("search_text only searches .txt and .md files")
        return self


class ReadFileArgs(_Args):
    file_id: str = Field(pattern=r"^f[1-9][0-9]{0,8}$")
    start_line: int = Field(default=1, ge=1)
    max_lines: int | None = Field(default=None, ge=1)
    """Lowered to the engine's line limit when larger."""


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
