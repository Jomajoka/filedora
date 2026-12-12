"""Every limit in one place. Starting values from the design; tune them after the baseline."""

from dataclasses import dataclass

from filedora.documents.pdf import PdfLimits
from filedora.tools.context import ToolLimits

MAX_RESULTS = 20
MAX_ENTRIES_EXAMINED = 10_000
MAX_FILE_BYTES = 1024 * 1024
MAX_READ_LINES = 200
MAX_READ_CHARS = 8_000
MAX_SNIPPETS = 3
MAX_SNIPPET_CHARS = 200
MAX_CACHED_TEXT_BYTES = 64 * 1024 * 1024
READ_THREADS = 2
"""Threads reading files ahead of a search: kept low so a search does not load the computer."""
"""Memory for the file text one run keeps, so repeated searches do not reread files."""
RUN_TIMEOUT_SECONDS = 300
"""A whole run: one agent question, or one ``filedora search``."""
MODEL_REQUEST_TIMEOUT_SECONDS = 120
"""One request to the model; never longer than the time left in the run."""
MAX_TURNS = 6
"""Model requests per question, including repair attempts."""
MAX_TOOL_CALLS_PER_TURN = 1
MAX_CANDIDATES = 8
"""Files the search flow shows the model to choose from (``engine/flow.py``)."""
MAX_REPAIRS = 2
"""Invalid replies the model may correct, per question."""


@dataclass(frozen=True)
class AgentLimits:
    max_turns: int = MAX_TURNS
    max_repairs: int = MAX_REPAIRS
    request_timeout_seconds: float = MODEL_REQUEST_TIMEOUT_SECONDS
    run_timeout_seconds: float = RUN_TIMEOUT_SECONDS


AGENT_LIMITS = AgentLimits()

PDF_LIMITS = PdfLimits(
    max_pdf_bytes=20 * 1024 * 1024,
    seconds_per_file=5.0,
    seconds_per_run=30.0,
    max_text_bytes=1024 * 1024,
    worker_memory_bytes=512 * 1024 * 1024,
    seconds_to_start=10.0,
)
"""PDF extraction (see ``documents/pdf.py``). The worker memory limit applies on Linux only."""

TOOL_LIMITS = ToolLimits(
    max_results=MAX_RESULTS,
    max_entries=MAX_ENTRIES_EXAMINED,
    max_file_bytes=MAX_FILE_BYTES,
    max_read_lines=MAX_READ_LINES,
    max_read_chars=MAX_READ_CHARS,
    max_snippets=MAX_SNIPPETS,
    max_snippet_chars=MAX_SNIPPET_CHARS,
    max_cached_text_bytes=MAX_CACHED_TEXT_BYTES,
    pdf=PDF_LIMITS,
    read_threads=READ_THREADS,
)
