"""The search benchmark only ever creates and searches its own generated files."""

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "bench_search.py"


def bench(*args: str | Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - local script, invented files
        [sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True, check=False
    )


def test_reports_a_row_per_thread_count_in_a_new_folder(tmp_path: Path) -> None:
    dest = tmp_path / "bench"
    result = bench(dest, "--files", "12", "--threads", "1,2")
    assert result.returncode == 0, result.stderr
    rows = [
        line for line in result.stdout.splitlines() if line.startswith("| ") and "s |" not in line
    ]
    assert [row.split("|")[1].strip() for row in rows] == ["1", "2"]
    # The destination is kept, and holds only the files the script generated.
    files = sorted(path.name for path in dest.rglob("*") if path.is_file())
    assert len(files) == 24
    assert all(name.startswith("note-") for name in files)


def test_refuses_a_folder_that_already_has_files(tmp_path: Path) -> None:
    folder = tmp_path / "mine"
    folder.mkdir()
    (folder / "mine.txt").write_text("keep me", encoding="utf-8")
    result = bench(folder, "--files", "3")
    assert result.returncode == 2
    assert "only uses its own files" in result.stderr
    assert [path.name for path in folder.iterdir()] == ["mine.txt"]
    assert (folder / "mine.txt").read_text(encoding="utf-8") == "keep me"


def test_refuses_a_file_as_destination(tmp_path: Path) -> None:
    target = tmp_path / "file.txt"
    target.write_text("keep me", encoding="utf-8")
    assert bench(target, "--files", "3").returncode == 2
    assert target.read_text(encoding="utf-8") == "keep me"


def test_without_a_destination_its_temporary_folder_is_removed(tmp_path: Path) -> None:
    env_tmp = tmp_path / "tmp"
    env_tmp.mkdir()
    result = subprocess.run(  # noqa: S603 - local script, invented files
        [sys.executable, str(SCRIPT), "--files", "5", "--threads", "1"],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "TMP": str(env_tmp), "TEMP": str(env_tmp), "TMPDIR": str(env_tmp)},
    )
    assert result.returncode == 0, result.stderr
    assert list(env_tmp.iterdir()) == []


def test_refuses_bad_numbers(tmp_path: Path) -> None:
    assert bench(tmp_path / "a", "--files", "0").returncode == 2
    assert bench(tmp_path / "b", "--threads", "1,0").returncode == 2
    assert not (tmp_path / "a").exists() and not (tmp_path / "b").exists()
