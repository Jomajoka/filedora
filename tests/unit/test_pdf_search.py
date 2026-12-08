"""PDF text in search_text, read_file and the keyword search, on generated PDFs.

PDFs are read through the file policy as bytes and parsed by the PDF worker (tested on its own
in ``tests/security/test_pdf_extraction.py``). Here: the tools find and read PDF text, each PDF
is extracted at most once per run, filters and size limits apply before a PDF is opened,
skipped PDFs are reported, and no worker outlives its run.
"""

import json
import subprocess
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, ClassVar

import pytest
from typer.testing import CliRunner

from filedora.cli.app import app
from filedora.clock import FixedClock
from filedora.documents.pdf import PdfExtractor
from filedora.engine import service
from filedora.engine.agent import run_agent
from filedora.engine.flow import run_flow
from filedora.engine.limits import TOOL_LIMITS
from filedora.models.fake import FakeModelClient, tool_call_reply
from filedora.policy.access import FileEntry, FilePolicy
from filedora.tools import context as context_module
from filedora.tools.baseline import keyword_search
from filedora.tools.context import ToolContext, ToolLimits
from filedora.tools.read import read_file
from filedora.tools.schemas import ReadFileArgs, SearchTextArgs, parse_args
from filedora.tools.search import search_text
from filedora.types import ReadResponse, SearchResponse, ToolError
from tests.fixtures import make_tree, set_modified
from tests.pdfs import encrypt_pdf, make_pdf

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=IST)
OFFER = make_pdf(
    [
        ["Offer letter", "We are pleased to confirm your placement."],
        ["You will report to the design lead."],
    ]
)
runner = CliRunner()


class CountingPolicy(FilePolicy):
    """The real file policy, counting reads of PDF files per name.

    ``read_text`` is built on ``read_bytes``, so only ``.pdf`` names are counted.
    """

    def __init__(self, folders: list[str]) -> None:
        super().__init__(folders)
        self.byte_reads: Counter[str] = Counter()

    def read_bytes(self, entry: FileEntry, *, max_bytes: int) -> bytes:
        if entry.name.endswith(".pdf"):
            self.byte_reads[entry.name] += 1
        return super().read_bytes(entry, max_bytes=max_bytes)


@pytest.fixture
def notes(tmp_path: Path) -> Path:
    root = make_tree(tmp_path / "allowed" / "Notes", {"meeting.md": "Design lead meeting notes"})
    (root / "offer.pdf").write_bytes(OFFER)
    (root / "old-report.pdf").write_bytes(make_pdf([["Old placement report"]]))
    set_modified(root / "offer.pdf", datetime(2026, 11, 10, 12, tzinfo=IST))
    set_modified(root / "old-report.pdf", datetime(2025, 1, 10, 12, tzinfo=IST))
    set_modified(root / "meeting.md", datetime(2026, 11, 20, 12, tzinfo=IST))
    return root.resolve()


def context(folder: Path, limits: ToolLimits = TOOL_LIMITS) -> tuple[ToolContext, CountingPolicy]:
    policy = CountingPolicy([str(folder)])
    return ToolContext(policy=policy, clock=FixedClock(NOW), limits=limits), policy


def text(ctx: ToolContext, **raw: Any) -> SearchResponse:
    args = parse_args(SearchTextArgs, raw)
    assert isinstance(args, SearchTextArgs), args
    return search_text(ctx, args)


def read(ctx: ToolContext, file_id: str) -> ReadResponse | ToolError:
    args = parse_args(ReadFileArgs, {"file_id": file_id})
    assert isinstance(args, ReadFileArgs), args
    return read_file(ctx, args)


def names(response: SearchResponse) -> list[str]:
    return [hit.file.name for hit in response.hits]


def test_search_text_finds_words_inside_a_pdf(notes: Path) -> None:
    ctx, _ = context(notes)
    with ctx:
        response = text(ctx, terms=["placement", "confirm"])
    assert names(response)[0] == "offer.pdf"
    (hit,) = [h for h in response.hits if h.file.name == "offer.pdf"]
    assert hit.matched_on == ("text",)
    assert any("confirm your placement" in s.text for s in hit.snippets)


def test_search_text_can_ask_for_pdfs_only(notes: Path) -> None:
    ctx, policy = context(notes)
    with ctx:
        assert sorted(names(text(ctx, terms=["design"], extensions=["pdf"]))) == ["offer.pdf"]
        assert names(text(ctx, terms=["design"], extensions=["md"])) == ["meeting.md"]
    assert policy.byte_reads == Counter({"offer.pdf": 1, "old-report.pdf": 1})


def test_md_only_search_never_opens_a_pdf(notes: Path) -> None:
    ctx, policy = context(notes)
    with ctx:
        text(ctx, terms=["design"], extensions=["md"])
    assert policy.byte_reads == Counter()


def test_date_filters_apply_before_a_pdf_is_opened(notes: Path) -> None:
    ctx, policy = context(notes)
    with ctx:
        response = text(ctx, terms=["placement"], modified_from="2026-11-01")
    assert names(response) == ["offer.pdf"]
    assert policy.byte_reads["old-report.pdf"] == 0


def test_read_file_reads_the_lines_of_a_pdf(notes: Path) -> None:
    ctx, _ = context(notes)
    with ctx:
        (hit,) = [h for h in text(ctx, terms=["report to"]).hits]
        result = read(ctx, hit.file.file_id)
    assert isinstance(result, ReadResponse)
    assert "You will report to the design lead." in result.text.splitlines()
    assert result.total_lines >= 3


def test_keyword_search_finds_pdf_text(notes: Path) -> None:
    ctx, _ = context(notes)
    with ctx:
        response = keyword_search(ctx, ["placement"])
    assert sorted(names(response)) == ["offer.pdf", "old-report.pdf"]
    assert all(hit.matched_on == ("text",) for hit in response.hits)


def test_each_pdf_is_extracted_once_per_run(notes: Path) -> None:
    ctx, policy = context(notes)
    with ctx:
        first = text(ctx, terms=["placement"])
        text(ctx, terms=["design"])
        keyword_search(ctx, ["lead"])
        offer = next(h for h in first.hits if h.file.name == "offer.pdf")
        assert isinstance(read(ctx, offer.file.file_id), ReadResponse)
    assert set(policy.byte_reads.values()) == {1}


def test_pdfs_over_the_size_limit_are_never_opened(notes: Path) -> None:
    limits = replace(TOOL_LIMITS, pdf=replace(TOOL_LIMITS.pdf, max_pdf_bytes=100))
    ctx, policy = context(notes, limits)
    with ctx:
        response = text(ctx, terms=["placement"])
    assert response.hits == ()
    assert response.skipped_counts == {"too_large": 2}
    assert policy.byte_reads == Counter()


def test_skipped_pdfs_are_counted_by_reason(notes: Path) -> None:
    (notes / "locked.pdf").write_bytes(encrypt_pdf(make_pdf([["placement"]]), "secret"))
    (notes / "scan.pdf").write_bytes(make_pdf([[]]))
    (notes / "broken.pdf").write_bytes(b"%PDF-1.4 not really a pdf")
    ctx, _ = context(notes)
    with ctx:
        response = text(ctx, terms=["placement"])
    assert sorted(names(response)) == ["offer.pdf", "old-report.pdf"]
    assert response.skipped_counts == {"encrypted": 1, "no_text": 1, "parse_failed": 1}
    assert response.truncated is False


def test_a_skipped_pdf_marks_an_agent_answer_as_missing_files(notes: Path) -> None:
    (notes / "locked.pdf").write_bytes(encrypt_pdf(make_pdf([["placement"]]), "secret"))
    model = FakeModelClient(
        [
            tool_call_reply("search_text", {"terms": ["placement"]}),
            tool_call_reply("finish", {"file_ids": ["f1"]}),
        ]
    )
    result = run_agent(
        "where is my offer", model=model, policy=FilePolicy([str(notes)]), clock=FixedClock(NOW)
    )
    assert result.status == "ok"
    assert "files_missed" in result.warnings
    assert result.skipped_counts.get("encrypted") == 1


class RecordingExtractor(PdfExtractor):
    """The real extractor, remembering every worker process it used and whether it was closed.

    The run must close its extractor itself; a safety net would kill a forgotten worker later,
    so checking the processes alone would not show a missing close.
    """

    processes: ClassVar[list["subprocess.Popen[bytes]"]] = []
    unclosed: ClassVar[set[int]] = set()

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        RecordingExtractor.unclosed.add(id(self))

    def close(self) -> None:
        RecordingExtractor.unclosed.discard(id(self))
        super().close()

    def extract(self, data: bytes) -> str:
        try:
            return super().extract(data)
        finally:
            if self.process is not None:
                RecordingExtractor.processes.append(self.process)


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> list["subprocess.Popen[bytes]"]:
    RecordingExtractor.processes = []
    RecordingExtractor.unclosed = set()
    monkeypatch.setattr(context_module, "PdfExtractor", RecordingExtractor)
    return RecordingExtractor.processes


def test_no_worker_outlives_an_agent_run(
    notes: Path, recorded: list["subprocess.Popen[bytes]"]
) -> None:
    model = FakeModelClient(
        [
            tool_call_reply("search_text", {"terms": ["placement"]}),
            tool_call_reply("finish", {"file_ids": ["f1"]}),
        ]
    )
    run_agent("find it", model=model, policy=FilePolicy([str(notes)]), clock=FixedClock(NOW))
    assert recorded
    assert all(process.poll() is not None for process in recorded)
    assert RecordingExtractor.unclosed == set()


def test_no_worker_outlives_an_agent_run_that_fails(
    notes: Path, recorded: list["subprocess.Popen[bytes]"]
) -> None:
    class Broken(FakeModelClient):
        def chat(self, *args: Any, **kwargs: Any) -> Any:
            if self.calls:
                raise RuntimeError("unexpected failure")
            return super().chat(*args, **kwargs)

    model = Broken([tool_call_reply("search_text", {"terms": ["placement"]})])
    with pytest.raises(RuntimeError):
        run_agent("find it", model=model, policy=FilePolicy([str(notes)]), clock=FixedClock(NOW))
    assert recorded
    assert all(process.poll() is not None for process in recorded)
    assert RecordingExtractor.unclosed == set()


def test_the_search_flow_finds_pdf_text_and_stops_its_worker(
    notes: Path, recorded: list["subprocess.Popen[bytes]"]
) -> None:
    def pick_offer(messages: Any) -> Any:
        content = messages[-1].content
        shown = json.loads(content[content.index("{") :])["candidates"]
        ids = {c["file"]["name"]: c["file"]["file_id"] for c in shown}
        return tool_call_reply("finish", {"file_ids": [ids["offer.pdf"]]})

    model = FakeModelClient(
        [tool_call_reply("suggest_words", {"words": ["placement"]}), pick_offer]
    )
    result = run_flow(
        "find my internship offer",
        model=model,
        policy=FilePolicy([str(notes)]),
        clock=FixedClock(NOW),
    )
    assert [hit.file.name for hit in result.hits] == ["offer.pdf"]
    assert recorded
    assert all(process.poll() is not None for process in recorded)
    assert RecordingExtractor.unclosed == set()


def test_no_worker_outlives_a_search_flow_that_fails(
    notes: Path, recorded: list["subprocess.Popen[bytes]"]
) -> None:
    model = FakeModelClient([tool_call_reply("suggest_words", {"words": ["placement"]})])
    with pytest.raises(AssertionError):  # The fake model has no reply left for the pick.
        run_flow("find it", model=model, policy=FilePolicy([str(notes)]), clock=FixedClock(NOW))
    assert recorded
    assert all(process.poll() is not None for process in recorded)
    assert RecordingExtractor.unclosed == set()


def test_filedora_search_finds_pdf_text_and_stops_its_worker(
    notes: Path, recorded: list["subprocess.Popen[bytes]"]
) -> None:
    assert runner.invoke(app, ["folders", "add", str(notes)]).exit_code == 0
    result = runner.invoke(app, ["search", "placement", "--json"])
    assert result.exit_code == 0, result.stderr
    found = [hit["name"] for hit in json.loads(result.stdout)["hits"]]
    assert sorted(found) == ["offer.pdf", "old-report.pdf"]
    assert recorded
    assert all(process.poll() is not None for process in recorded)
    assert RecordingExtractor.unclosed == set()
    assert service.search("placement").response.hits
