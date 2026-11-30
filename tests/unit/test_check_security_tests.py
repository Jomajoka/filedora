"""The guard that stops security tests from being removed or skipped without approval."""

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "check_security_tests.py"

BASE = """
import sys

import pytest

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows-specific rule")


def test_hidden_files_are_skipped() -> None:
    assert 1
    assert 2


@windows_only
def test_junction_is_not_followed() -> None:
    assert 1


@pytest.mark.parametrize("name", [".env", "id_rsa", "site.pem"])
def test_denied(name: str) -> None:
    assert name


class TestReading:
    def test_reads_text(self) -> None:
        assert 1
"""


def write(folder: Path, files: dict[str, str]) -> Path:
    folder.mkdir()
    for name, content in files.items():
        (folder / name).write_text(textwrap.dedent(content), encoding="utf-8")
    return folder


def guard(
    tmp_path: Path, head: dict[str, str], *, approved: bool = False
) -> subprocess.CompletedProcess[str]:
    base_dir = write(tmp_path / "base", {"test_policy.py": BASE})
    head_dir = write(tmp_path / "head", head)
    args = [sys.executable, str(SCRIPT), str(base_dir), str(head_dir)]
    if approved:
        args.append("--approved")
    return subprocess.run(  # noqa: S603 - local script, invented test files
        args, capture_output=True, text=True, check=False
    )


def edit(old: str, new: str) -> dict[str, str]:
    assert old in BASE
    return {"test_policy.py": BASE.replace(old, new)}


def test_unchanged_tests_pass(tmp_path: Path) -> None:
    result = guard(tmp_path, {"test_policy.py": BASE})
    assert result.returncode == 0, result.stdout + result.stderr
    assert "No security tests were removed or skipped" in result.stdout


def test_existing_platform_skip_is_allowed(tmp_path: Path) -> None:
    head = BASE + "\n\ndef test_new() -> None:\n    assert 1\n"
    result = guard(tmp_path, {"test_policy.py": head})
    assert result.returncode == 0, result.stdout


def test_added_test_with_platform_skip_is_allowed(tmp_path: Path) -> None:
    head = BASE + "\n\n@windows_only\ndef test_new_windows_rule() -> None:\n    assert 1\n"
    result = guard(tmp_path, {"test_policy.py": head})
    assert result.returncode == 0, result.stdout


def test_added_file_with_module_skip_is_allowed(tmp_path: Path) -> None:
    new_file = 'import pytest\n\npytestmark = pytest.mark.skipif(True, reason="x")\n\n'
    new_file += "def test_new() -> None:\n    assert 1\n"
    result = guard(tmp_path, {"test_policy.py": BASE, "test_new.py": new_file})
    assert result.returncode == 0, result.stdout


def test_removed_test_fails(tmp_path: Path) -> None:
    result = guard(
        tmp_path,
        edit("def test_hidden_files_are_skipped() -> None:\n    assert 1\n    assert 2\n", ""),
    )
    assert result.returncode == 1
    assert "test_policy.py::test_hidden_files_are_skipped" in result.stdout
    assert "security-tests-approved" in result.stdout


def test_renamed_test_fails(tmp_path: Path) -> None:
    result = guard(tmp_path, edit("def test_hidden_files_are_skipped", "def test_hidden_skipped"))
    assert result.returncode == 1
    assert "test_policy.py::test_hidden_files_are_skipped" in result.stdout


def test_removed_method_fails(tmp_path: Path) -> None:
    result = guard(tmp_path, edit("def test_reads_text(self)", "def helper(self)"))
    assert result.returncode == 1
    assert "test_policy.py::TestReading::test_reads_text" in result.stdout


def test_deleted_file_fails(tmp_path: Path) -> None:
    result = guard(tmp_path, {"test_other.py": "def test_other() -> None:\n    assert 1\n"})
    assert result.returncode == 1
    assert "test_policy.py::test_junction_is_not_followed" in result.stdout


def test_new_skip_marker_on_existing_test_fails(tmp_path: Path) -> None:
    result = guard(
        tmp_path,
        edit(
            "def test_hidden_files_are_skipped",
            '@pytest.mark.skip(reason="flaky")\ndef test_hidden_files_are_skipped',
        ),
    )
    assert result.returncode == 1
    assert "test_policy.py::test_hidden_files_are_skipped" in result.stdout


def test_new_skip_alias_on_existing_test_fails(tmp_path: Path) -> None:
    result = guard(
        tmp_path,
        edit(
            "def test_hidden_files_are_skipped", "@windows_only\ndef test_hidden_files_are_skipped"
        ),
    )
    assert result.returncode == 1


@pytest.mark.parametrize(
    "marker",
    ["@pytest.mark.xfail", "@pytest.mark.skipif(True, reason='x')", "@pytest.mark.skip"],
)
def test_new_skip_or_xfail_on_existing_method_fails(tmp_path: Path, marker: str) -> None:
    result = guard(
        tmp_path, edit("    def test_reads_text", f"    {marker}\n    def test_reads_text")
    )
    assert result.returncode == 1
    assert "TestReading::test_reads_text" in result.stdout


def test_new_class_skip_fails(tmp_path: Path) -> None:
    result = guard(tmp_path, edit("class TestReading:", "@pytest.mark.skip\nclass TestReading:"))
    assert result.returncode == 1
    assert "TestReading::test_reads_text" in result.stdout


def test_changed_skip_condition_fails(tmp_path: Path) -> None:
    head = BASE.replace("@windows_only\n", '@pytest.mark.skipif(True, reason="x")\n')
    result = guard(tmp_path, {"test_policy.py": head})
    assert result.returncode == 1
    assert "test_policy.py::test_junction_is_not_followed" in result.stdout


def test_changed_skip_alias_fails(tmp_path: Path) -> None:
    result = guard(tmp_path, edit('sys.platform != "win32"', "True"))
    assert result.returncode == 1
    assert "windows_only" in result.stdout


def test_new_skip_call_in_body_fails(tmp_path: Path) -> None:
    result = guard(tmp_path, edit("    assert 1\n    assert 2\n", '    pytest.skip("later")\n'))
    assert result.returncode == 1
    assert "test_policy.py::test_hidden_files_are_skipped" in result.stdout


@pytest.mark.parametrize(
    "line",
    [
        'pytestmark = pytest.mark.skip(reason="later")',
        'pytest.importorskip("missing_module")',
        'missing = pytest.importorskip("missing_module")',
        'pytest.skip("later", allow_module_level=True)',
    ],
)
def test_new_module_skip_in_existing_file_fails(tmp_path: Path, line: str) -> None:
    result = guard(tmp_path, edit("import pytest\n", f"import pytest\n\n{line}\n"))
    assert result.returncode == 1
    assert "test_policy.py" in result.stdout


def test_new_xfail_param_fails(tmp_path: Path) -> None:
    result = guard(tmp_path, edit('"id_rsa"', 'pytest.param("id_rsa", marks=pytest.mark.xfail)'))
    assert result.returncode == 1
    assert "test_policy.py::test_denied" in result.stdout


def test_changed_conftest_fails(tmp_path: Path) -> None:
    head = {"test_policy.py": BASE, "conftest.py": "def pytest_collection_modifyitems(items):\n"}
    head["conftest.py"] += "    items.clear()\n"
    result = guard(tmp_path, head)
    assert result.returncode == 1
    assert "conftest.py" in result.stdout


def test_fewer_asserts_warns_but_passes(tmp_path: Path) -> None:
    result = guard(tmp_path, edit("    assert 1\n    assert 2\n", "    assert 1\n"))
    assert result.returncode == 0, result.stdout
    assert "Warning" in result.stdout
    assert "test_policy.py::test_hidden_files_are_skipped" in result.stdout


def test_fewer_parametrize_cases_warns_but_passes(tmp_path: Path) -> None:
    result = guard(tmp_path, edit(', "site.pem"', ""))
    assert result.returncode == 0, result.stdout
    assert "Warning" in result.stdout
    assert "test_policy.py::test_denied" in result.stdout


def test_unparsable_file_fails(tmp_path: Path) -> None:
    result = guard(tmp_path, {"test_policy.py": BASE + "\ndef broken(:\n"})
    assert result.returncode == 1
    assert "test_policy.py" in result.stdout


def test_approved_label_lets_a_removal_pass_but_still_lists_it(tmp_path: Path) -> None:
    result = guard(tmp_path, edit("def test_reads_text(self)", "def helper(self)"), approved=True)
    assert result.returncode == 0, result.stdout
    assert "TestReading::test_reads_text" in result.stdout
    assert "approved" in result.stdout


def test_missing_folder_is_a_usage_error(tmp_path: Path) -> None:
    head_dir = write(tmp_path / "head", {"test_policy.py": BASE})
    result = subprocess.run(  # noqa: S603 - local script, invented test files
        [sys.executable, str(SCRIPT), str(tmp_path / "missing"), str(head_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2


def test_real_security_tests_pass_against_themselves() -> None:
    folder = REPO / "tests" / "security"
    result = subprocess.run(  # noqa: S603 - local script, the repository's own tests
        [sys.executable, str(SCRIPT), str(folder), str(folder)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
