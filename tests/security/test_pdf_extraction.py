"""The PDF worker process: hostile PDFs cannot hang, crash or flood FileDora. Safety tests:
never weaken, skip or delete them.

PDFs are parsed in a separate worker process that receives only the file's bytes. A PDF that
takes too long, a worker that crashes or floods its output, and a question that spends too long
on PDFs all end in a skipped file with a reason, and the next PDF still works. Hangs and crashes
are played by ``tests/pdf_fake_worker.py``; everything else uses the real worker and generated
PDFs.
"""

import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

from filedora.documents.pdf import PdfExtractor, PdfLimits, worker_command
from filedora.engine.limits import PDF_LIMITS
from filedora.policy.access import FileSkipped, SkipReason
from tests.pdfs import encrypt_pdf, make_pdf

FAKE_WORKER = Path(__file__).parent.parent / "pdf_fake_worker.py"
FAST = PdfLimits(
    max_pdf_bytes=1024 * 1024,
    seconds_per_file=1.0,
    seconds_per_run=30.0,
    max_text_bytes=1024 * 1024,
    worker_memory_bytes=PDF_LIMITS.worker_memory_bytes,
    seconds_to_start=60.0,
)
linux_only = pytest.mark.skipif(sys.platform != "linux", reason="memory limit is Linux-only")


def fake(mode: str, limits: PdfLimits = FAST) -> PdfExtractor:
    return PdfExtractor(limits, command=[sys.executable, str(FAKE_WORKER), mode])


def skip_reason(extractor: PdfExtractor, data: bytes) -> SkipReason:
    with pytest.raises(FileSkipped) as info:
        extractor.extract(data)
    return info.value.reason


def test_the_real_worker_extracts_text() -> None:
    with PdfExtractor(FAST) as extractor:
        text = extractor.extract(make_pdf([["Offer letter", "Confirm your placement."]]))
    assert "Confirm your placement." in text


def test_the_real_worker_reports_why_a_pdf_is_skipped() -> None:
    with PdfExtractor(FAST) as extractor:
        assert skip_reason(extractor, encrypt_pdf(make_pdf([["x"]]), "secret")) == (
            SkipReason.ENCRYPTED
        )
        assert skip_reason(extractor, make_pdf([[]])) == SkipReason.NO_TEXT
        assert skip_reason(extractor, b"not a pdf") == SkipReason.PARSE_FAILED
        assert "still works" in extractor.extract(make_pdf([["still works"]]))
        assert extractor.workers_started == 1


def test_the_real_worker_refuses_text_over_the_limit() -> None:
    with PdfExtractor(replace(FAST, max_text_bytes=100)) as extractor:
        data = make_pdf([["A line of invented text for the size limit."] * 10])
        assert skip_reason(extractor, data) == SkipReason.TOO_LARGE


def test_pdfs_over_the_size_limit_are_never_sent() -> None:
    with fake("echo", replace(FAST, max_pdf_bytes=10)) as extractor:
        assert skip_reason(extractor, b"x" * 11) == SkipReason.TOO_LARGE
        assert extractor.workers_started == 0


def test_the_worker_receives_exactly_the_bytes() -> None:
    data = bytes(range(256)) * 4
    with fake("echo") as extractor:
        reply = extractor.extract(data)
    assert reply.startswith(f"received {len(data)} ")


def test_the_worker_command_names_no_file_and_runs_isolated() -> None:
    command = worker_command(PDF_LIMITS)
    assert command[:4] == [sys.executable, "-I", "-m", "filedora.documents.worker"]
    assert all(part.isdigit() for part in command[4:])


def test_the_worker_ignores_modules_planted_in_the_current_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Isolated mode: a pypdf.py in the current folder must not be imported by the worker.
    planted = tmp_path / "planted-ran"
    (tmp_path / "pypdf.py").write_text(
        f"open({str(planted)!r}, 'w').close()\nraise SystemExit(9)\n", encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    with PdfExtractor(FAST) as extractor:
        assert "safe" in extractor.extract(make_pdf([["safe"]]))
    assert not planted.exists()


def test_a_pdf_that_hangs_is_stopped_at_its_time_limit_and_the_next_one_works() -> None:
    with fake("echo") as extractor:
        started = time.monotonic()
        assert skip_reason(extractor, b"hang") == SkipReason.TIME_LIMIT
        assert time.monotonic() - started < FAST.seconds_per_file + 2
        assert extractor.extract(b"next").startswith("received 4 ")
        assert extractor.workers_started == 2


def test_a_worker_that_crashes_skips_the_pdf_and_the_next_one_works() -> None:
    with fake("echo") as extractor:
        assert skip_reason(extractor, b"crash") == SkipReason.PARSE_FAILED
        assert extractor.extract(b"next").startswith("received 4 ")
        assert extractor.workers_started == 2


def test_a_reply_over_the_limit_skips_the_pdf() -> None:
    with fake("echo", replace(FAST, max_text_bytes=1024)) as extractor:
        assert skip_reason(extractor, b"huge") == SkipReason.PARSE_FAILED
        assert extractor.extract(b"next").startswith("received 4 ")


def test_a_worker_that_never_reads_cannot_block_a_large_send() -> None:
    with fake("no-read") as extractor:
        started = time.monotonic()
        assert skip_reason(extractor, b"x" * (900 * 1024)) == SkipReason.TIME_LIMIT
        assert time.monotonic() - started < FAST.seconds_per_file + 2


def test_a_worker_that_never_starts_skips_the_pdf() -> None:
    with fake("never-ready", replace(FAST, seconds_to_start=1.0)) as extractor:
        started = time.monotonic()
        assert skip_reason(extractor, b"anything") == SkipReason.PARSE_FAILED
        assert time.monotonic() - started < 3


def test_the_question_budget_stops_further_pdfs() -> None:
    # Each hang waits out its full 0.5 s, so two of them spend the 1 s budget.
    limits = replace(FAST, seconds_per_file=0.5, seconds_per_run=1.0)
    with fake("echo", limits) as extractor:
        started = time.monotonic()
        reasons = [skip_reason(extractor, b"hang") for _ in range(2)]
        assert reasons == [SkipReason.TIME_LIMIT] * 2
        workers = extractor.workers_started
        # The budget is spent: nothing more is sent, and no worker is started.
        assert skip_reason(extractor, b"quick") == SkipReason.TIME_LIMIT
        assert extractor.workers_started == workers
        assert time.monotonic() - started < limits.seconds_per_run + 2


def test_close_stops_the_worker() -> None:
    extractor = fake("echo")
    extractor.extract(b"start it")
    process = extractor.process
    assert process is not None
    extractor.close()
    assert process.poll() is not None
    with pytest.raises(RuntimeError, match="closed"):
        extractor.extract(b"after close")


@linux_only
def test_the_worker_memory_limit_applies() -> None:
    # 32 MiB of address space is too little to even load pypdf, so the worker fails and the
    # PDF is skipped instead of FileDora running out of memory.
    with PdfExtractor(replace(FAST, worker_memory_bytes=32 * 1024 * 1024)) as extractor:
        assert skip_reason(extractor, make_pdf([["x"]])) == SkipReason.PARSE_FAILED
