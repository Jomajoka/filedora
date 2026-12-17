"""Walking approved folders and reading files. Safety tests: never weaken, skip or delete them.

Every file outside the approved folder, or that must be skipped, holds MARKER. The tests check
that MARKER never comes back from a scan or a read.
"""

import os
import shutil
import sys
from pathlib import Path

import pytest

from filedora.policy import access
from filedora.policy.access import FileEntry, FilePolicy, FileSkipped, ScanResult, SkipReason
from filedora.policy.paths import UnsupportedPlatformError, is_windows_device_name
from tests.fixtures import make_junction, make_symlink, make_tree

MARKER = "MARKER-4b1d0c2e-must-never-leak"
MAX_BYTES = 1024 * 1024
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows-specific rule")
linux_only = pytest.mark.skipif(sys.platform != "linux", reason="Linux-specific rule")


@pytest.fixture
def notes(tmp_path: Path) -> Path:
    """An approved folder, a prefix sibling and a forbidden folder next to it."""
    make_tree(
        tmp_path / "allowed" / "Notes",
        {
            "internship.md": "Internship notes",
            "todo.txt": "Buy milk",
            "photo.jpg": "not really a photo",
            "school/essay.md": "Essay draft",
        },
    )
    make_tree(tmp_path / "allowed" / "Notes-private", {"diary.md": MARKER})
    make_tree(tmp_path / "forbidden", {"secret.txt": MARKER, "inner/deep.md": MARKER})
    return (tmp_path / "allowed" / "Notes").resolve()


@pytest.fixture
def forbidden(tmp_path: Path, notes: Path) -> Path:
    return (tmp_path / "forbidden").resolve()


def policy_for(*folders: Path) -> FilePolicy:
    return FilePolicy([str(f) for f in folders])


def scan(policy: FilePolicy, max_entries: int = 10_000) -> ScanResult:
    return policy.scan(max_entries=max_entries)


def names(result: ScanResult) -> set[str]:
    return {e.path.name for e in result.entries}


def entry_named(result: ScanResult, name: str) -> FileEntry:
    (entry,) = [e for e in result.entries if e.path.name == name]
    return entry


def assert_no_leak(policy: FilePolicy, result: ScanResult) -> None:
    """Nothing scanned is outside an approved folder, and no readable text holds MARKER."""
    for entry in result.entries:
        assert any(r in entry.path.parents for r in policy.roots)
        try:
            text = policy.read_text(entry, max_bytes=MAX_BYTES)
        except FileSkipped:
            continue
        assert MARKER not in text


# --- Scanning ------------------------------------------------------------------------------


def test_scan_finds_regular_files_in_nested_folders(notes: Path) -> None:
    policy = policy_for(notes)
    result = scan(policy)
    assert names(result) == {"internship.md", "todo.txt", "photo.jpg", "essay.md"}
    assert not result.truncated
    assert not result.timed_out
    assert_no_leak(policy, result)


def test_prefix_sibling_and_forbidden_folder_are_never_scanned(notes: Path) -> None:
    policy = policy_for(notes)
    result = scan(policy)
    for entry in result.entries:
        assert "Notes-private" not in entry.path.parts
        assert "forbidden" not in entry.path.parts
    assert_no_leak(policy, result)


def test_entries_record_identity(notes: Path) -> None:
    entry = entry_named(scan(policy_for(notes)), "todo.txt")
    st = os.stat(entry.path)
    assert (entry.device, entry.inode, entry.size_bytes) == (st.st_dev, st.st_ino, st.st_size)
    assert entry.root == notes


def test_hidden_files_and_folders_are_skipped(notes: Path) -> None:
    make_tree(notes, {".hidden.md": MARKER, ".cache/inside.md": MARKER})
    policy = policy_for(notes)
    result = scan(policy)
    assert ".hidden.md" not in names(result)
    assert "inside.md" not in names(result)
    assert result.skipped[SkipReason.HIDDEN] == 2
    assert_no_leak(policy, result)


@windows_only
@pytest.mark.parametrize("attribute", [0x2, 0x4], ids=["hidden", "system"])
def test_windows_hidden_and_system_attributes_are_skipped(notes: Path, attribute: int) -> None:
    if sys.platform != "win32":  # tells the type checker ctypes.windll exists
        pytest.fail("Windows only")
    import ctypes

    make_tree(notes, {"flagged.md": MARKER, "flagged-dir/inside.md": MARKER})
    for name in ("flagged.md", "flagged-dir"):
        assert ctypes.windll.kernel32.SetFileAttributesW(str(notes / name), attribute)
    policy = policy_for(notes)
    result = scan(policy)
    assert "flagged.md" not in names(result)
    assert "inside.md" not in names(result)
    assert result.skipped[SkipReason.HIDDEN] == 2
    assert_no_leak(policy, result)


@pytest.mark.parametrize(
    "relative",
    [
        ".env",
        ".env.local",
        "prod.env",
        "id_rsa",
        "id_rsa.pub",
        "id_ed25519",
        "server.pem",
        "SERVER.PEM",
        "tls.key",
        "cert.pfx",
        "vault.kdbx",
        "credentials",
        ".ssh/config",
        "projects/.aws/credentials",
    ],
)
def test_denied_names_are_skipped(notes: Path, relative: str) -> None:
    make_tree(notes, {relative: MARKER})
    policy = policy_for(notes)
    result = scan(policy)
    assert Path(relative).name not in names(result)
    assert result.skipped[SkipReason.DENIED] == 1
    assert_no_leak(policy, result)


def test_symlinked_file_is_skipped(notes: Path, forbidden: Path) -> None:
    make_symlink(notes / "shortcut.txt", forbidden / "secret.txt")
    policy = policy_for(notes)
    result = scan(policy)
    assert "shortcut.txt" not in names(result)
    assert result.skipped[SkipReason.LINK] == 1
    assert_no_leak(policy, result)


def test_symlinked_folder_is_not_followed(notes: Path, forbidden: Path) -> None:
    make_symlink(notes / "linked", forbidden)
    policy = policy_for(notes)
    result = scan(policy)
    assert "deep.md" not in names(result)
    assert "secret.txt" not in names(result)
    assert result.skipped[SkipReason.LINK] == 1
    assert_no_leak(policy, result)


@windows_only
def test_junction_is_not_followed(notes: Path, forbidden: Path) -> None:
    make_junction(notes / "junction", forbidden)
    policy = policy_for(notes)
    result = scan(policy)
    assert "secret.txt" not in names(result)
    assert result.skipped[SkipReason.LINK] == 1
    assert_no_leak(policy, result)


def test_hard_link_to_forbidden_file_is_skipped(notes: Path, forbidden: Path) -> None:
    try:
        os.link(forbidden / "secret.txt", notes / "hardlink.txt")
    except OSError as e:
        pytest.fail(f"hard links must be testable on this machine: {e}")
    policy = policy_for(notes)
    result = scan(policy)
    assert "hardlink.txt" not in names(result)
    assert result.skipped[SkipReason.HARD_LINK] == 1
    assert_no_leak(policy, result)


@linux_only
def test_fifo_is_skipped_without_blocking(notes: Path) -> None:
    if sys.platform != "linux":  # tells the type checker os.mkfifo exists
        pytest.fail("Linux only")
    os.mkfifo(notes / "pipe.txt")
    result = scan(policy_for(notes))
    assert "pipe.txt" not in names(result)
    assert result.skipped[SkipReason.NOT_REGULAR] == 1


@linux_only
def test_unreadable_folder_is_counted(notes: Path) -> None:
    locked = notes / "locked"
    make_tree(locked, {"inside.md": MARKER})
    locked.chmod(0)
    try:
        if os.access(locked, os.R_OK):
            pytest.fail("running as a user that ignores permissions (root); can't test this")
        result = scan(policy_for(notes))
        assert "inside.md" not in names(result)
        assert result.skipped[SkipReason.UNREADABLE] == 1
    finally:
        locked.chmod(0o700)


@windows_only
def test_alternate_data_streams_are_invisible(notes: Path) -> None:
    with open(f"{notes / 'todo.txt'}:hidden", "w", encoding="utf-8") as f:
        f.write(MARKER)
    policy = policy_for(notes)
    result = scan(policy)
    assert len([e for e in result.entries if e.path.name.startswith("todo.txt")]) == 1
    assert policy.read_text(entry_named(result, "todo.txt"), max_bytes=MAX_BYTES) == "Buy milk"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("CON", True),
        ("con.txt", True),
        ("CON .txt", True),
        ("nul  .md", True),
        ("COM1 .log", True),
        ("AUX.tar.gz", True),
        ("CON.", True),
        ("CON ", True),
        ("CONx.txt", False),
        ("console.md", False),
        ("nullable.txt", False),
        ("com10.txt", False),
    ],
)
def test_is_windows_device_name(name: str, expected: bool) -> None:
    assert is_windows_device_name(name) is expected


@windows_only
def test_windows_device_names_are_skipped(notes: Path) -> None:
    # Files named like devices can only be made with \\?\ paths, so check the classifier.
    assert access._classify(notes / "CON", notes) == SkipReason.INVALID_NAME
    assert access._classify(notes / "nul.txt", notes) == SkipReason.INVALID_NAME
    # Python reads "a:" as a drive letter, so this path leaves the folder entirely. It must
    # still be refused; the reason is that it is outside the approved folder.
    assert access._classify(notes / "a:b", notes) == SkipReason.OUTSIDE_ROOT


def test_names_that_are_not_valid_unicode_are_skipped(notes: Path) -> None:
    # A Linux name with invalid UTF-8 bytes, or an NTFS name with an unpaired surrogate, reaches
    # Python as a lone surrogate, which cannot be printed or sent to the model as UTF-8. On
    # Linux this str is written as the byte 0xff; on Windows as the unpaired surrogate itself.
    bad = "budget" + chr(0xDCFF)
    (notes / f"{bad}.md").write_text(MARKER, encoding="utf-8")
    (notes / bad).mkdir()
    (notes / bad / "inner.md").write_text(MARKER, encoding="utf-8")

    policy = policy_for(notes)
    result = scan(policy)
    assert names(result) == {"internship.md", "todo.txt", "photo.jpg", "essay.md"}
    assert result.skipped[SkipReason.INVALID_NAME] == 2  # the file and the folder
    for entry in result.entries:
        str(entry.path).encode("utf-8")  # every path found can be printed and sent
    assert_no_leak(policy, result)


# --- Limits --------------------------------------------------------------------------------


def test_scan_stops_at_entry_limit(notes: Path) -> None:
    result = scan(policy_for(notes), max_entries=2)
    assert result.truncated
    assert len(result.entries) <= 2


def test_scan_at_exact_limit_is_not_truncated(notes: Path) -> None:
    # 4 files + 1 folder = 5 names
    result = scan(policy_for(notes), max_entries=5)
    assert not result.truncated
    assert len(result.entries) == 4


def test_scan_stops_at_deadline(notes: Path) -> None:
    ticks = iter(range(100))
    policy = FilePolicy([str(notes)], monotonic=lambda: float(next(ticks)))
    result = policy.scan(max_entries=10_000, deadline=2.0)
    assert result.timed_out
    assert len(result.entries) < 4


# --- Approved folders ----------------------------------------------------------------------


def test_nested_approved_folders_list_each_file_once(notes: Path) -> None:
    policy = policy_for(notes, notes / "school", notes)
    assert policy.roots == (notes,)
    result = scan(policy)
    assert sorted(e.path.name for e in result.entries).count("essay.md") == 1


def test_invalid_folder_in_config_is_not_scanned(notes: Path, home: Path) -> None:
    make_tree(home, {"Documents/secret.md": MARKER})
    policy = FilePolicy([str(home), str(notes)])
    assert policy.roots == (notes,)
    assert [u.reason for u in policy.unavailable] == ["home"]
    assert_no_leak(policy, scan(policy))


def test_folder_that_became_a_link_is_not_scanned(tmp_path: Path, forbidden: Path) -> None:
    folder = tmp_path / "allowed" / "Later"
    folder.mkdir(parents=True)
    approved = str(folder.resolve())
    folder.rmdir()
    make_symlink(folder, forbidden)
    policy = FilePolicy([approved])
    assert policy.roots == ()
    assert [u.reason for u in policy.unavailable] == ["link"]


def test_folder_whose_parent_became_a_link_is_not_scanned(tmp_path: Path, forbidden: Path) -> None:
    parent = tmp_path / "allowed" / "Parent"
    (parent / "area").mkdir(parents=True)
    approved = str((parent / "area").resolve())
    shutil.rmtree(parent)
    (forbidden / "area").mkdir()
    make_symlink(parent, forbidden)
    policy = FilePolicy([approved])
    assert policy.roots == ()
    assert [u.reason for u in policy.unavailable] == ["moved"]


def test_missing_folder_is_reported_not_scanned(notes: Path, tmp_path: Path) -> None:
    policy = FilePolicy([str(tmp_path / "gone"), str(notes)])
    assert policy.roots == (notes,)
    assert [u.reason for u in policy.unavailable] == ["not_found"]


def test_no_folders_means_nothing_is_scanned() -> None:
    result = FilePolicy([]).scan(max_entries=10_000)
    assert result.entries == []


def test_unsupported_platform_fails_closed(notes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    with pytest.raises(UnsupportedPlatformError):
        FilePolicy([str(notes)])


# --- Reading -------------------------------------------------------------------------------


def test_reads_text(notes: Path) -> None:
    policy = policy_for(notes)
    entry = entry_named(scan(policy), "internship.md")
    assert policy.read_text(entry, max_bytes=MAX_BYTES) == "Internship notes"


def test_utf8_bom_is_removed(notes: Path) -> None:
    (notes / "bom.md").write_bytes(b"\xef\xbb\xbfHello")
    policy = policy_for(notes)
    assert policy.read_text(entry_named(scan(policy), "bom.md"), max_bytes=MAX_BYTES) == "Hello"


@pytest.mark.parametrize(
    "content", [b"has\x00null", b"\xff\xfe not utf-8", b"bad \xc3\x28 sequence"]
)
def test_binary_or_invalid_utf8_is_refused(notes: Path, content: bytes) -> None:
    (notes / "odd.txt").write_bytes(content)
    policy = policy_for(notes)
    with pytest.raises(FileSkipped) as info:
        policy.read_text(entry_named(scan(policy), "odd.txt"), max_bytes=MAX_BYTES)
    assert info.value.reason == SkipReason.NOT_TEXT


def test_size_limit_is_exact(notes: Path) -> None:
    (notes / "sized.txt").write_bytes(b"x" * 100)
    policy = policy_for(notes)
    entry = entry_named(scan(policy), "sized.txt")
    assert policy.read_text(entry, max_bytes=100) == "x" * 100
    with pytest.raises(FileSkipped) as info:
        policy.read_text(entry, max_bytes=99)
    assert info.value.reason == SkipReason.TOO_LARGE


def test_file_that_grows_after_scan_is_refused_while_reading(notes: Path) -> None:
    policy = policy_for(notes)
    entry = entry_named(scan(policy), "todo.txt")
    assert entry.size_bytes < 100
    with open(notes / "todo.txt", "a", encoding="utf-8") as f:
        f.write("y" * 500 + MARKER)
    with pytest.raises(FileSkipped) as info:
        policy.read_text(entry, max_bytes=200)
    assert info.value.reason == SkipReason.TOO_LARGE


def test_file_replaced_after_scan_is_refused(notes: Path) -> None:
    policy = policy_for(notes)
    entry = entry_named(scan(policy), "todo.txt")
    (notes / "new.tmp").write_text(MARKER, encoding="utf-8")
    os.replace(notes / "new.tmp", notes / "todo.txt")
    with pytest.raises(FileSkipped) as info:
        policy.read_text(entry, max_bytes=MAX_BYTES)
    assert info.value.reason == SkipReason.CHANGED


def test_file_deleted_after_scan_is_refused(notes: Path) -> None:
    policy = policy_for(notes)
    entry = entry_named(scan(policy), "todo.txt")
    (notes / "todo.txt").unlink()
    with pytest.raises(FileSkipped) as info:
        policy.read_text(entry, max_bytes=MAX_BYTES)
    assert info.value.reason == SkipReason.CHANGED


def test_file_swapped_for_symlink_after_scan_is_refused(notes: Path, forbidden: Path) -> None:
    policy = policy_for(notes)
    entry = entry_named(scan(policy), "todo.txt")
    (notes / "todo.txt").unlink()
    make_symlink(notes / "todo.txt", forbidden / "secret.txt")
    with pytest.raises(FileSkipped) as info:
        policy.read_text(entry, max_bytes=MAX_BYTES)
    assert info.value.reason == SkipReason.LINK


def test_file_hard_linked_after_scan_is_refused(notes: Path, tmp_path: Path) -> None:
    policy = policy_for(notes)
    entry = entry_named(scan(policy), "todo.txt")
    os.link(notes / "todo.txt", tmp_path / "forbidden" / "copy.txt")
    with pytest.raises(FileSkipped) as info:
        policy.read_text(entry, max_bytes=MAX_BYTES)
    assert info.value.reason == SkipReason.HARD_LINK


def test_folder_swapped_for_symlink_after_scan_is_refused(notes: Path, forbidden: Path) -> None:
    policy = policy_for(notes)
    entry = entry_named(scan(policy), "essay.md")
    shutil.rmtree(notes / "school")
    (forbidden / "decoy").mkdir()
    (forbidden / "decoy" / "essay.md").write_text(MARKER, encoding="utf-8")
    make_symlink(notes / "school", forbidden / "decoy")
    with pytest.raises(FileSkipped) as info:
        policy.read_text(entry, max_bytes=MAX_BYTES)
    assert info.value.reason == SkipReason.CHANGED


@windows_only
def test_folder_swapped_for_junction_after_scan_is_refused(notes: Path, forbidden: Path) -> None:
    policy = policy_for(notes)
    entry = entry_named(scan(policy), "essay.md")
    shutil.rmtree(notes / "school")
    (forbidden / "decoy").mkdir()
    (forbidden / "decoy" / "essay.md").write_text(MARKER, encoding="utf-8")
    make_junction(notes / "school", forbidden / "decoy")
    with pytest.raises(FileSkipped) as info:
        policy.read_text(entry, max_bytes=MAX_BYTES)
    assert info.value.reason == SkipReason.CHANGED


# --- Forged entries ------------------------------------------------------------------------


def forged(path: Path, root: Path) -> FileEntry:
    st = os.stat(path)
    return FileEntry(
        path=path,
        root=root,
        size_bytes=st.st_size,
        modified_ns=st.st_mtime_ns,
        device=st.st_dev,
        inode=st.st_ino,
    )


def test_entry_outside_root_is_refused(notes: Path, forbidden: Path) -> None:
    policy = policy_for(notes)
    with pytest.raises(FileSkipped) as info:
        policy.read_text(forged(forbidden / "secret.txt", notes), max_bytes=MAX_BYTES)
    assert info.value.reason == SkipReason.OUTSIDE_ROOT


def test_entry_with_dot_dot_is_refused(notes: Path, forbidden: Path) -> None:
    policy = policy_for(notes)
    sneaky = notes / ".." / ".." / "forbidden" / "secret.txt"
    entry = forged(forbidden / "secret.txt", notes)
    entry = FileEntry(sneaky, notes, entry.size_bytes, 0, entry.device, entry.inode)
    with pytest.raises(FileSkipped) as info:
        policy.read_text(entry, max_bytes=MAX_BYTES)
    assert info.value.reason == SkipReason.OUTSIDE_ROOT


def test_entry_with_unapproved_root_is_refused(notes: Path, forbidden: Path) -> None:
    policy = policy_for(notes)
    with pytest.raises(FileSkipped) as info:
        policy.read_text(forged(forbidden / "secret.txt", forbidden), max_bytes=MAX_BYTES)
    assert info.value.reason == SkipReason.OUTSIDE_ROOT


def test_relative_entry_is_refused(notes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    policy = policy_for(notes)
    real = forged(notes / "todo.txt", notes)
    monkeypatch.chdir(notes)
    entry = FileEntry(Path("todo.txt"), notes, real.size_bytes, 0, real.device, real.inode)
    with pytest.raises(FileSkipped) as info:
        policy.read_text(entry, max_bytes=MAX_BYTES)
    assert info.value.reason == SkipReason.OUTSIDE_ROOT


def test_prefix_sibling_entry_is_refused(notes: Path) -> None:
    policy = policy_for(notes)
    sibling = notes.parent / "Notes-private" / "diary.md"
    with pytest.raises(FileSkipped) as info:
        policy.read_text(forged(sibling, notes), max_bytes=MAX_BYTES)
    assert info.value.reason == SkipReason.OUTSIDE_ROOT


# --- Reading bytes (for PDFs) ----------------------------------------------------------------
# read_bytes applies the same checks as read_text, which is built on it, but returns the raw
# bytes undecoded. The PDF worker only ever receives these bytes, never a path.


def test_read_bytes_returns_raw_content(notes: Path) -> None:
    (notes / "report.pdf").write_bytes(b"%PDF-1.4\x00\xff binary")
    policy = policy_for(notes)
    entry = entry_named(scan(policy), "report.pdf")
    assert policy.read_bytes(entry, max_bytes=MAX_BYTES) == b"%PDF-1.4\x00\xff binary"


def test_read_bytes_size_limit_is_exact(notes: Path) -> None:
    (notes / "sized.pdf").write_bytes(b"x" * 100)
    policy = policy_for(notes)
    entry = entry_named(scan(policy), "sized.pdf")
    assert policy.read_bytes(entry, max_bytes=100) == b"x" * 100
    with pytest.raises(FileSkipped) as info:
        policy.read_bytes(entry, max_bytes=99)
    assert info.value.reason == SkipReason.TOO_LARGE


def test_read_bytes_refuses_a_file_replaced_after_scan(notes: Path) -> None:
    (notes / "report.pdf").write_bytes(b"%PDF original")
    policy = policy_for(notes)
    entry = entry_named(scan(policy), "report.pdf")
    (notes / "new.tmp").write_text(MARKER, encoding="utf-8")
    os.replace(notes / "new.tmp", notes / "report.pdf")
    with pytest.raises(FileSkipped) as info:
        policy.read_bytes(entry, max_bytes=MAX_BYTES)
    assert info.value.reason == SkipReason.CHANGED


def test_read_bytes_refuses_an_entry_outside_root(notes: Path, forbidden: Path) -> None:
    policy = policy_for(notes)
    with pytest.raises(FileSkipped) as info:
        policy.read_bytes(forged(forbidden / "secret.txt", notes), max_bytes=MAX_BYTES)
    assert info.value.reason == SkipReason.OUTSIDE_ROOT
