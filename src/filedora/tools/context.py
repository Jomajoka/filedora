"""What a tool call needs: the file policy, a clock, limits and this run's file IDs.

The engine builds one context per run. Tools receive their limits here instead of importing
them, so ``tools/`` never depends on ``engine/``.
"""

import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from filedora.clock import Clock
from filedora.policy.access import FileEntry, FilePolicy
from filedora.types import FileRecord


@dataclass(frozen=True)
class ToolLimits:
    max_results: int
    """Hits returned per search."""
    max_entries: int
    """Files and folders examined per search."""
    max_file_bytes: int
    """Largest file searched or read."""
    max_read_lines: int
    max_read_chars: int
    max_snippets: int
    max_snippet_chars: int


class FileRegistry:
    """Short IDs (``f1``, ``f2``, ...) for the files found during one run.

    The model only ever sees IDs and reads files by ID, so it never supplies a path. The same
    path always gets the same ID within a run.
    """

    def __init__(self) -> None:
        self._by_id: dict[str, FileEntry] = {}
        self._ids: dict[str, str] = {}

    def register(self, entry: FileEntry) -> str:
        key = os.path.normcase(str(entry.path))
        file_id = self._ids.get(key)
        if file_id is None:
            file_id = f"f{len(self._ids) + 1}"
            self._ids[key] = file_id
        # Keep the newest identity, so a later read checks against the latest scan.
        self._by_id[file_id] = entry
        return file_id

    def get(self, file_id: str) -> FileEntry | None:
        return self._by_id.get(file_id)


@dataclass
class ToolContext:
    policy: FilePolicy
    clock: Clock
    limits: ToolLimits
    files: FileRegistry = field(default_factory=FileRegistry)
    deadline: float | None = None
    """A value of ``monotonic`` after which searches stop. Give the policy the same clock."""
    monotonic: Callable[[], float] = time.monotonic

    def record(self, entry: FileEntry) -> FileRecord:
        """Describe ``entry`` for output, registering its ID."""
        return FileRecord(
            file_id=self.files.register(entry),
            path=str(entry.path),
            name=entry.name,
            extension=extension_of(entry.path),
            size_bytes=entry.size_bytes,
            modified_at=self.clock.local_time(entry.modified_ns / 1_000_000_000),
        )


def extension_of(path: Path) -> str:
    return path.suffix[1:].lower()
