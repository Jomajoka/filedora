import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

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


def test_success_prints_what_was_created(tmp_path: Path) -> None:
    root = tmp_path / "demo"
    result = generate(root)
    assert result.returncode == 0, result.stderr
    count = len([path for path in root.rglob("*") if path.is_file()])
    assert result.stdout.splitlines() == [
        f"Created a demo folder with {count} files at {root}",
        f"To try it, run: filedora folders add {root}",
    ]
    assert result.stderr == ""


def test_success_message_shows_the_path_as_typed(tmp_path: Path) -> None:
    result = subprocess.run(  # noqa: S603 - local script, invented paths
        [sys.executable, str(SCRIPT), "./typed-demo", "--today", "2026-11-29"],
        capture_output=True,
        text=True,
        check=False,
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[1] == "To try it, run: filedora folders add ./typed-demo"


def test_refusal_prints_nothing_on_stdout(tmp_path: Path) -> None:
    root = tmp_path / "demo"
    root.write_text("keep", encoding="utf-8")
    result = generate(root)
    assert result.returncode == 2
    assert result.stdout == ""
    assert "destination is a file" in result.stderr
