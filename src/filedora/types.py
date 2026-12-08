"""Typed results shared by the tools, the engine and the CLI.

Every model rejects unknown fields and is immutable once built. Paths, dates and snippets shown
to the user come from these records, never from model text.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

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
    "unknown_tool",
    "invalid_reply",
    "repeated_call",
]


class ToolError(_Record):
    """A tool call that could not be carried out.

    ``message`` is shown to the model, so it must never reveal anything outside the approved
    folders.
    """

    code: ToolErrorCode
    message: str


ToolName = Literal[
    "search_files", "search_text", "read_file", "finish", "suggest_words", "search_again"
]


class ToolSpec(_Record):
    """A tool as described to the model: its name, what it does and a JSON Schema."""

    name: ToolName
    description: str
    parameters: dict[str, Any]


MAX_NOTE_CHARS = 500
"""Longest note the model may give with ``finish``."""

AgentStatus = Literal[
    "ok",
    "no_matches",
    "step_limit",
    "timeout",
    "invalid_model_output",
    "model_error",
]

AgentWarning = Literal["search_truncated", "files_missed", "folders_unavailable"]
"""Why a run's searches may have missed files (see ``filedora search``'s "incomplete")."""

TraceStatus = Literal[
    "ok",
    "tool_error",
    "invalid_output",
    "repeated_call",
    "model_error",
    "timeout",
]


class TraceEvent(_Record):
    """One step of a run, as ``--verbose`` shows it.

    There are deliberately no free text fields: no search terms, paths, file text or anything
    the model wrote can be recorded here.
    """

    step: int = Field(ge=1)
    tool: ToolName | None
    """``None`` when the reply had no valid tool call."""
    argument_count: int = Field(ge=0)
    status: TraceStatus
    duration_ms: float = Field(ge=0)


class AgentStats(_Record):
    turns: int = Field(ge=0)
    """Model requests made, including repairs."""
    tool_calls: int = Field(ge=0)
    invalid_outputs: int = Field(ge=0)
    repairs_used: int = Field(ge=0)
    duration_seconds: float = Field(ge=0)


class AgentResult(_Record):
    """The outcome of one question.

    ``hits`` are built from the engine's own records for the IDs the model chose, never from
    model text. Only ``ok`` has hits; a run that stops at a limit returns none.
    """

    status: AgentStatus
    hits: tuple[SearchHit, ...] = ()
    note: str | None = Field(default=None, max_length=MAX_NOTE_CHARS)
    """Written by the model: show it labelled as such, and sanitized."""
    warnings: tuple[AgentWarning, ...] = ()
    skipped_counts: dict[str, int] = Field(default_factory=dict)
    """Files and folders skipped during the run's searches, by reason."""
    stats: AgentStats

    @model_validator(mode="after")
    def _hits_match_status(self) -> "AgentResult":
        if self.status == "ok" and not self.hits:
            raise ValueError("an ok result needs at least one hit")
        if self.status != "ok" and self.hits:
            raise ValueError(f"a {self.status} result has no hits")
        return self


def utc_offset_aware(value: datetime) -> bool:
    """True when ``value`` has a timezone with a known UTC offset."""
    return value.tzinfo is not None and value.utcoffset() is not None
