import io
import json
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import pytest
from pypdf import PdfReader
from typer.testing import CliRunner

from filedora.cli.app import app

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "make_demo_folder.py"


def generate(root: Path, today: str = "2026-11-29") -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - local script, invented paths
        [sys.executable, str(SCRIPT), str(root), "--today", today],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("existing", [True, False])
def test_creates_dated_demo(tmp_path: Path, existing: bool) -> None:
    root = tmp_path / "demo"
    if existing:
        root.mkdir()
    result = generate(root)
    assert result.returncode == 0, result.stderr
    files = [path for path in root.rglob("*") if path.is_file()]
    assert len(files) >= 12
    assert len({path.parent for path in files if path.parent != root}) >= 4
    assert (root / "Notes/.private-draft.md").is_file()
    assert (root / ".env").is_file()
    assert (root / "Photos/beach.jpg").is_file()
    days = {datetime.fromtimestamp(path.stat().st_mtime).date() for path in files}
    assert {
        date(2026, 11, 29),
        date(2026, 11, 28),
        date(2026, 11, 1),
        date(2026, 10, 31),
        date(2025, 12, 31),
    } <= days


@pytest.mark.parametrize("directory", [True, False])
def test_refuses_occupied_destination(tmp_path: Path, directory: bool) -> None:
    root = tmp_path / "demo"
    if directory:
        root.mkdir()
    marker = root / ".keep" if directory else root
    marker.write_text("keep", encoding="utf-8")
    result = generate(root)
    assert result.returncode == 2
    assert "destination" in result.stderr
    assert marker.read_text(encoding="utf-8") == "keep"
    if directory:
        assert list(root.iterdir()) == [marker]
    else:
        assert "is a file, not a folder" in result.stderr


def test_prints_summary_and_next_step_on_success(tmp_path: Path) -> None:
    root = tmp_path / "demo"
    result = generate(root)
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    files = [path for path in root.rglob("*") if path.is_file()]
    assert result.stdout == (
        f"Created a demo folder with {len(files)} files at {root}\n"
        f"To try it, run: filedora folders add {root}\n"
    )


def test_refusal_prints_nothing_to_stdout(tmp_path: Path) -> None:
    root = tmp_path / "demo"
    root.write_text("keep", encoding="utf-8")
    result = generate(root)
    assert result.returncode == 2
    assert result.stdout == ""
    assert "Cannot create demo at destination" in result.stderr


def test_preserves_typed_relative_path_in_stdout(tmp_path: Path) -> None:
    typed = "./typed-demo"
    result = subprocess.run(  # noqa: S603 - local script, invented paths
        [sys.executable, str(SCRIPT), typed, "--today", "2026-11-29"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    created = [path for path in (tmp_path / "typed-demo").rglob("*") if path.is_file()]
    assert result.stdout == (
        f"Created a demo folder with {len(created)} files at {typed}\n"
        f"To try it, run: filedora folders add {typed}\n"
    )


def test_demo_includes_dated_text_pdfs(tmp_path: Path) -> None:
    root = tmp_path / "demo"
    assert generate(root).returncode == 0
    expected = {
        "Letters/offer-letter.pdf": (date(2026, 11, 1), "confirm your placement"),
        "Travel/ferry-booking.pdf": (date(2026, 10, 31), "morning ferry to Cloudberry Isle"),
    }
    for name, (day, phrase) in expected.items():
        path = root / name
        data = path.read_bytes()
        assert data.startswith(b"%PDF-")
        assert datetime.fromtimestamp(path.stat().st_mtime).date() == day
        text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(data)).pages)
        assert phrase in text


def test_search_finds_text_inside_the_demo_pdf(tmp_path: Path) -> None:
    # The offer letter says "placement", never "internship": only its text can match.
    root = tmp_path / "demo"
    assert generate(root).returncode == 0
    runner = CliRunner()
    assert runner.invoke(app, ["folders", "add", str(root)]).exit_code == 0
    result = runner.invoke(app, ["search", "placement", "--json"])
    assert result.exit_code == 0, result.stderr
    data = json.loads(result.stdout)
    (hit,) = data["hits"]
    assert hit["name"] == "offer-letter.pdf"
    assert any("placement" in snippet["text"] for snippet in hit["snippets"])
    assert data["incomplete"] is False
    assert data["skipped_counts"] == {"denied": 1, "hidden": 1}
