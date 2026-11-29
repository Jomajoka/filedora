"""Every limit in one place. Starting values from the design; tune them after the baseline."""

from filedora.tools.context import ToolLimits

MAX_RESULTS = 20
MAX_ENTRIES_EXAMINED = 10_000
MAX_FILE_BYTES = 1024 * 1024
MAX_READ_LINES = 200
MAX_READ_CHARS = 8_000
MAX_SNIPPETS = 3
MAX_SNIPPET_CHARS = 200
RUN_TIMEOUT_SECONDS = 300
"""A whole run: one agent question, or one ``filedora search``."""

TOOL_LIMITS = ToolLimits(
    max_results=MAX_RESULTS,
    max_entries=MAX_ENTRIES_EXAMINED,
    max_file_bytes=MAX_FILE_BYTES,
    max_read_lines=MAX_READ_LINES,
    max_read_chars=MAX_READ_CHARS,
    max_snippets=MAX_SNIPPETS,
    max_snippet_chars=MAX_SNIPPET_CHARS,
)
