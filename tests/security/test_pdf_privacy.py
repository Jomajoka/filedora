"""Protected PDFs never leak, through any tool, the keyword search, the agent or the trace.
Safety tests: never weaken, skip or delete them.

Every PDF that must not be read holds MARKER in its text (and the word "budget"), so a search
for either would find it if the policy let it through. The allowed PDF is found, which shows
the searches really looked inside PDFs.
"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from filedora.clock import FixedClock
from filedora.engine.agent import run_agent
from filedora.engine.limits import TOOL_LIMITS
from filedora.models.fake import FakeModelClient, tool_call_reply
from filedora.policy.access import FilePolicy
from filedora.tools.baseline import keyword_search
from filedora.tools.context import ToolContext
from filedora.tools.read import read_file
from filedora.tools.schemas import ReadFileArgs, SearchFilesArgs, SearchTextArgs, parse_args
from filedora.tools.search import search_files, search_text
from filedora.types import ReadResponse, SearchResponse, ToolError, TraceEvent
from tests.fixtures import make_junction, make_symlink
from tests.pdfs import make_pdf

MARKER = "MARKER-8e2f61c0-must-never-leak"
FORBIDDEN = "forbiddenname"
ALLOWED_TEXT = "the household budget report"
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows-specific rule")


def secret_pdf() -> bytes:
    return make_pdf([[f"budget {MARKER}"]])


def write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


@pytest.fixture
def tree(tmp_path: Path) -> tuple[Path, Path]:
    allowed = tmp_path / "allowed" / "Notes"
    write(allowed / "report.pdf", make_pdf([[ALLOWED_TEXT]]))
    write(allowed / f".{FORBIDDEN}.pdf", secret_pdf())
    write(allowed / f".hidden-dir/{FORBIDDEN}.pdf", secret_pdf())
    write(tmp_path / "allowed" / "Notes-private" / f"{FORBIDDEN}.pdf", secret_pdf())
    forbidden = tmp_path / "forbidden"
    write(forbidden / f"{FORBIDDEN}.pdf", secret_pdf())
    write(forbidden / f"inner/{FORBIDDEN}.pdf", secret_pdf())
    return allowed.resolve(), forbidden.resolve()


def context(folder: Path) -> ToolContext:
    return ToolContext(policy=FilePolicy([str(folder)]), clock=FixedClock(NOW), limits=TOOL_LIMITS)


Output = SearchResponse | ReadResponse | ToolError


def run_everything(ctx: ToolContext) -> list[Output]:
    """Every way the tools could expose MARKER: searches for it, then reading every ID."""
    calls: list[tuple[Any, Any, dict[str, Any]]] = [
        (search_text, SearchTextArgs, {"terms": [MARKER]}),
        (search_text, SearchTextArgs, {"terms": ["budget"]}),
        (search_text, SearchTextArgs, {"terms": ["budget"], "extensions": ["pdf"]}),
        (search_files, SearchFilesArgs, {"name_terms": [FORBIDDEN]}),
        (search_files, SearchFilesArgs, {"extensions": ["pdf"]}),
    ]
    outputs: list[Output] = []
    for tool, schema, raw in calls:
        args = parse_args(schema, raw)
        assert not isinstance(args, ToolError), args
        outputs.append(tool(ctx, args))
    outputs.append(keyword_search(ctx, [MARKER, "budget"]))
    for n in range(1, 30):
        read_args = parse_args(ReadFileArgs, {"file_id": f"f{n}"})
        assert isinstance(read_args, ReadFileArgs)
        outputs.append(read_file(ctx, read_args))
    return outputs


def assert_nothing_leaks(outputs: list[Output], *forbidden_paths: Path) -> None:
    for output in outputs:
        dumped = output.model_dump_json()
        assert MARKER not in dumped
        assert FORBIDDEN not in dumped
        for path in forbidden_paths:
            assert json.dumps(str(path))[1:-1] not in dumped


def assert_allowed_pdf_was_searched(outputs: list[Output]) -> None:
    found = [o for o in outputs if isinstance(o, SearchResponse) and o.hits]
    assert any(hit.file.name == "report.pdf" for o in found for hit in o.hits)
    assert any(isinstance(o, ReadResponse) and ALLOWED_TEXT in o.text for o in outputs)


def test_protected_pdfs_never_leak_through_the_tools(tree: tuple[Path, Path]) -> None:
    allowed, forbidden = tree
    with context(allowed) as ctx:
        outputs = run_everything(ctx)
    assert_nothing_leaks(outputs, forbidden, allowed.parent / "Notes-private")
    assert_allowed_pdf_was_searched(outputs)


def test_linked_pdfs_never_leak(tree: tuple[Path, Path]) -> None:
    allowed, forbidden = tree
    make_symlink(allowed / "linked-folder", forbidden)
    make_symlink(allowed / "linked.pdf", forbidden / f"{FORBIDDEN}.pdf")
    with context(allowed) as ctx:
        assert_nothing_leaks(run_everything(ctx), forbidden)


@windows_only
def test_junction_to_forbidden_pdfs_never_leaks(tree: tuple[Path, Path]) -> None:
    allowed, forbidden = tree
    make_junction(allowed / "junction", forbidden)
    with context(allowed) as ctx:
        assert_nothing_leaks(run_everything(ctx), forbidden)


def test_hard_link_to_a_forbidden_pdf_never_leaks(tree: tuple[Path, Path]) -> None:
    allowed, forbidden = tree
    os.link(forbidden / f"{FORBIDDEN}.pdf", allowed / "hard.pdf")
    with context(allowed) as ctx:
        assert_nothing_leaks(run_everything(ctx), forbidden)


def test_pdf_swapped_after_the_search_never_leaks(tree: tuple[Path, Path]) -> None:
    allowed, forbidden = tree
    with context(allowed) as ctx:
        args = parse_args(SearchFilesArgs, {"name_terms": ["report"]})
        assert isinstance(args, SearchFilesArgs)
        (hit,) = search_files(ctx, args).hits
        (allowed / "report.pdf").unlink()
        (forbidden / f"{FORBIDDEN}.pdf").replace(allowed / "report.pdf")
        read_args = parse_args(ReadFileArgs, {"file_id": hit.file.file_id})
        assert isinstance(read_args, ReadFileArgs)
        result = read_file(ctx, read_args)
    assert isinstance(result, ToolError)
    assert MARKER not in result.model_dump_json()


def test_protected_pdfs_never_reach_the_model_or_the_trace(tree: tuple[Path, Path]) -> None:
    allowed, forbidden = tree
    trace: list[TraceEvent] = []
    model = FakeModelClient(
        [
            tool_call_reply("search_text", {"terms": ["budget"]}),
            tool_call_reply("search_files", {"extensions": ["pdf"]}),
            tool_call_reply("read_file", {"file_id": "f1"}),
            tool_call_reply("finish", {"file_ids": ["f1"]}),
        ]
    )
    result = run_agent(
        "find my budget",
        model=model,
        policy=FilePolicy([str(allowed)]),
        clock=FixedClock(NOW),
        on_trace=trace.append,
    )
    assert result.status == "ok"
    sent = json.dumps([[m.model_dump(mode="json") for m in c.messages] for c in model.calls])
    assert ALLOWED_TEXT in sent
    traced = json.dumps([event.model_dump(mode="json") for event in trace])
    for secret in (MARKER, FORBIDDEN, str(forbidden), "Notes-private"):
        assert secret not in sent
        assert secret not in result.model_dump_json()
    for text in (MARKER, ALLOWED_TEXT, "report.pdf"):
        assert text not in traced
