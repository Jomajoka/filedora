"""Typed results shared by the tools, the engine and the CLI.

Every model rejects unknown fields and is immutable once built. Paths, dates and snippets shown
to the user come from these records, never from model text.
"""

from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from filedora.tools.snippets import Snippet

MatchedOn = Literal["name", "text"]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FileRecord(_Record):
    """A file inside an approved folder, as found during this run."""

    file_id: str
    """Valid for one run only. The engine maps it back to the file."""
    path: str
    name: str
    extension: str
    """Lowercase, without the dot; empty when the name has no extension."""
    size_bytes: int = Field(ge=0)
    modified_at: AwareDatetime
    """Local time, with its UTC offset."""


class SearchHit(_Record):
    file: FileRecord
    matched_on: tuple[MatchedOn, ...]
    """Where the search terms were found; empty when only filters were used."""
    snippets: tuple[Snippet, ...] = ()


class SearchResponse(_Record):
    hits: tuple[SearchHit, ...]
    truncated: bool
    """True when the search may have missed files: too many results, the limit on files
    examined, or the deadline. Skipped files are counted separately."""
    skipped_counts: dict[str, int]
    """How many files or folders were skipped, by reason (``hidden``, ``not_text``, ...)."""


class ReadResponse(_Record):
    file: FileRecord
    start_line: int = Field(ge=1)
    """1-based number of the first line in ``text``."""
    line_count: int = Field(ge=0)
    """How many lines ``text`` holds."""
    total_lines: int = Field(ge=0)
    text: str
    truncated: bool
    """True when the file continues after ``text``."""


ToolErrorCode = Literal[
    "invalid_arguments",
    "unknown_file_id",
    "not_text_file",
    "file_unavailable",
]


class ToolError(_Record):
    """A tool call that could not be carried out.

    ``message`` is shown to the model, so it must never reveal anything outside the approved
    folders.
    """

    code: ToolErrorCode
    message: str


def utc_offset_aware(value: datetime) -> bool:
    """True when ``value`` has a timezone with a known UTC offset."""
    return value.tzinfo is not None and value.utcoffset() is not None
