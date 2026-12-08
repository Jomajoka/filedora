"""Which folders may be approved. These are safety tests: never weaken or skip them."""

import os
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest
from typer.testing import CliRunner

from filedora.cli.app import app
from filedora.cli.exit_codes import ExitCode
from filedora.policy import folders
from filedora.policy.folders import FolderRefused, RefusalReason, validate_folder
from filedora.policy.paths import is_within, same_path
from tests.fixtures import make_junction, make_symlink

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows-specific rule")
linux_only = pytest.mark.skipif(sys.platform != "linux", reason="Linux-specific rule")
runner = CliRunner()


def refused(raw: str) -> RefusalReason:
    with pytest.raises(FolderRefused) as info:
        validate_folder(raw)
    return info.value.reason


@pytest.fixture
def allowed(tmp_path: Path) -> Path:
    path = tmp_path / "allowed"
    path.mkdir()
    return path


# --- Accepted folders ---------------------------------------------------------------------


def test_accepts_ordinary_folder_and_returns_real_path(allowed: Path) -> None:
    assert validate_folder(str(allowed)) == allowed.resolve()


def test_accepts_folder_inside_home(home: Path) -> None:
    notes = home / "Notes"
    notes.mkdir()
    assert validate_folder(str(notes)) == notes.resolve()


def test_relative_path_is_made_absolute(
    tmp_path: Path, allowed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert validate_folder("allowed") == allowed.resolve()


def test_dot_dot_is_resolved(allowed: Path) -> None:
    (allowed / "sub").mkdir()
    assert validate_folder(str(allowed / "sub" / "..")) == allowed.resolve()


# --- Missing or wrong kind -----------------------------------------------------------------


def test_refuses_empty_path() -> None:
    assert refused("") == RefusalReason.INVALID
    assert refused("   ") == RefusalReason.INVALID


def test_refuses_missing_folder(tmp_path: Path) -> None:
    assert refused(str(tmp_path / "missing")) == RefusalReason.NOT_FOUND


def test_refuses_file(tmp_path: Path) -> None:
    file = tmp_path / "file.txt"
    file.write_text("x", encoding="utf-8")
    assert refused(str(file)) == RefusalReason.NOT_A_DIRECTORY


def test_refuses_null_character(allowed: Path) -> None:
    assert refused(str(allowed) + "\x00") == RefusalReason.INVALID


# A Linux name with invalid UTF-8 bytes, or an NTFS name with an unpaired surrogate, reaches
# Python as a lone surrogate. On Linux this str is created as the byte 0xff; on Windows as the
# unpaired surrogate itself. Such a path cannot be saved in the config or printed.
NOT_UNICODE = "notes" + chr(0xDCFF)


def test_refuses_a_folder_whose_name_is_not_valid_unicode(allowed: Path) -> None:
    bad = allowed / NOT_UNICODE
    bad.mkdir()
    assert refused(str(bad)) == RefusalReason.INVALID


def test_refuses_a_folder_inside_one_whose_name_is_not_valid_unicode(allowed: Path) -> None:
    inner = allowed / NOT_UNICODE / "inner"
    inner.mkdir(parents=True)
    assert refused(str(inner)) == RefusalReason.INVALID


def test_a_missing_path_that_is_not_valid_unicode_is_refused_as_invalid(allowed: Path) -> None:
    # The name typed is checked before the filesystem is asked about it.
    assert refused(str(allowed / NOT_UNICODE / "missing")) == RefusalReason.INVALID


def test_refuses_a_real_path_that_is_not_valid_unicode(allowed: Path) -> None:
    # The path typed is valid, but its linked parent leads to a name that is not.
    target = allowed / NOT_UNICODE
    (target / "inner").mkdir(parents=True)
    link = allowed / "linked-parent"
    if sys.platform == "win32":
        make_junction(link, target)
    else:
        make_symlink(link, target)
    assert refused(str(link / "inner")) == RefusalReason.INVALID


def test_folders_add_refuses_it_and_keeps_the_config(allowed: Path, config_file: Path) -> None:
    # Before, `folders add` crashed with UnicodeEncodeError while saving the config.
    good = allowed / "good"
    good.mkdir()
    assert runner.invoke(app, ["folders", "add", str(good)]).exit_code == ExitCode.OK
    before = config_file.read_bytes()

    bad = allowed / NOT_UNICODE
    bad.mkdir()
    result = runner.invoke(app, ["folders", "add", str(bad)])
    assert result.exit_code == ExitCode.USAGE_OR_CONFIG, result.stderr
    assert "refused" in result.stderr
    assert chr(0xDCFF) not in result.stderr
    assert config_file.read_bytes() == before


# --- Roots, home and system folders --------------------------------------------------------


def test_refuses_filesystem_or_drive_root(tmp_path: Path) -> None:
    assert refused(tmp_path.anchor) == RefusalReason.ROOT


def test_refuses_home_folder(home: Path) -> None:
    assert refused(str(home)) == RefusalReason.HOME


def test_refuses_folder_containing_home(tmp_path: Path) -> None:
    # tmp_path is the parent of the fake home folder, like C:\Users or /home.
    assert refused(str(tmp_path)) == RefusalReason.HOME


def test_refuses_system_folder_and_inside_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    system = tmp_path / "system"
    (system / "inner").mkdir(parents=True)
    monkeypatch.setattr(folders, "system_directories", lambda: (system,))
    assert refused(str(system)) == RefusalReason.SYSTEM
    assert refused(str(system / "inner")) == RefusalReason.SYSTEM


def test_system_folder_sibling_with_same_prefix_is_allowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    system = tmp_path / "system"
    sibling = tmp_path / "system-notes"
    system.mkdir()
    sibling.mkdir()
    monkeypatch.setattr(folders, "system_directories", lambda: (system,))
    assert validate_folder(str(sibling)) == sibling.resolve()


@windows_only
def test_refuses_real_windows_system_folders() -> None:
    assert refused(os.environ["SYSTEMROOT"]) == RefusalReason.SYSTEM
    assert refused(os.environ["PROGRAMFILES"]) == RefusalReason.SYSTEM


@linux_only
def test_refuses_real_linux_system_folders() -> None:
    assert refused("/etc") == RefusalReason.SYSTEM
    assert refused("/usr") == RefusalReason.SYSTEM


# --- Links and junctions -------------------------------------------------------------------


def test_refuses_folder_that_is_a_symlink(tmp_path: Path, allowed: Path) -> None:
    link = make_symlink(tmp_path / "link", allowed)
    assert refused(str(link)) == RefusalReason.LINK


def test_folder_below_a_symlink_is_stored_as_its_real_path(tmp_path: Path, allowed: Path) -> None:
    (allowed / "sub").mkdir()
    link = make_symlink(tmp_path / "link", allowed)
    result = validate_folder(str(link / "sub"))
    assert result == (allowed / "sub").resolve()
    assert "link" not in result.parts


@windows_only
def test_refuses_folder_that_is_a_junction(tmp_path: Path, allowed: Path) -> None:
    junction = make_junction(tmp_path / "junction", allowed)
    assert refused(str(junction)) == RefusalReason.LINK


# --- Network paths -------------------------------------------------------------------------


@pytest.mark.parametrize("raw", [r"\\server\share", "//server/share", r"\\?\C:\x", r"\\.\C:"])
def test_refuses_unc_and_device_paths(raw: str) -> None:
    assert refused(raw) == RefusalReason.NETWORK


@windows_only
def test_refuses_mapped_network_drive(allowed: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(folders, "_windows_drive_type", lambda root: 4)  # DRIVE_REMOTE
    assert refused(str(allowed)) == RefusalReason.NETWORK


@linux_only
def test_refuses_folder_on_network_mount(allowed: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mount = str(allowed.parent.resolve()).replace(" ", "\\040")
    fake = f"36 25 0:50 / {mount} rw,relatime shared:1 - nfs4 server:/export rw\n"
    monkeypatch.setattr(folders, "_read_mountinfo", lambda: fake)
    assert refused(str(allowed)) == RefusalReason.NETWORK


@linux_only
def test_fails_closed_without_mount_information(
    allowed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreadable() -> str:
        raise OSError("no /proc")

    monkeypatch.setattr(folders, "_read_mountinfo", unreadable)
    assert refused(str(allowed)) == RefusalReason.NETWORK


def test_mountinfo_longest_mount_point_wins() -> None:
    mountinfo = (
        "1 0 8:1 / / rw - ext4 /dev/sda1 rw\n"
        "2 1 0:50 / /mnt/share rw shared:1 - cifs //nas/share rw\n"
        "3 2 8:2 / /mnt/share/local rw - ext4 /dev/sdb1 rw\n"
        "4 1 0:51 / /mnt/with\\040space rw - fuse.sshfs host: rw\n"
    )
    assert folders.network_filesystem_for(Path("/home/a"), mountinfo) is None
    assert folders.network_filesystem_for(Path("/mnt/share/docs"), mountinfo) == "cifs"
    assert folders.network_filesystem_for(Path("/mnt/share-2"), mountinfo) is None
    assert folders.network_filesystem_for(Path("/mnt/share/local/x"), mountinfo) is None
    assert folders.network_filesystem_for(Path("/mnt/with space/x"), mountinfo) == "fuse.sshfs"


# --- Windows names -------------------------------------------------------------------------


@windows_only
@pytest.mark.parametrize("name", ["CON", "nul", "NUL.txt", "COM1", "lpt9", "CONIN$", "AUX "])
def test_refuses_windows_device_names(allowed: Path, name: str) -> None:
    assert refused(str(allowed / name)) == RefusalReason.INVALID


@windows_only
def test_refuses_alternate_data_streams(allowed: Path) -> None:
    assert refused(str(allowed) + ":stream") == RefusalReason.INVALID


@windows_only
def test_windows_paths_compare_case_insensitively() -> None:
    assert same_path(Path(r"C:\Users\A\Notes"), Path(r"c:\users\a\NOTES"))
    assert is_within(Path(r"C:\Users\A\Notes\x"), Path(r"c:\users\a\notes"))


# --- Component comparison -------------------------------------------------------------------


@pytest.mark.parametrize("cls", [PurePosixPath, PureWindowsPath])
def test_prefix_sibling_is_not_inside(cls: type[PurePosixPath] | type[PureWindowsPath]) -> None:
    notes = cls("/data/Notes")
    assert is_within(cls("/data/Notes/a.md"), notes)
    assert is_within(notes, notes)
    assert not is_within(cls("/data/Notes-private"), notes)
    assert not is_within(cls("/data/Notes-private/a.md"), notes)
    assert not is_within(cls("/data"), notes)
