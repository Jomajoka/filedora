"""All access to files inside approved folders.

Nothing else in FileDora lists approved folders or opens files in them. Everything here treats
file names and contents as untrusted:

- Approved folders are rechecked against the folder rules every time a policy is created, so a
  hand-edited config cannot widen access.
- Walking never follows symbolic links, junctions or other reparse points, and skips hidden
  files, denied names, files with more than one hard link and anything that is not a regular
  file or folder.
- Reading rechecks the file immediately before opening it, opens it read-only, then confirms the
  opened file is the same regular file that was checked. The size limit is enforced while
  reading, not only from earlier metadata.
"""

import itertools
import os
import stat
import sys
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from filedora.policy.denylist import is_denied
from filedora.policy.folders import FolderRefused, validate_folder
from filedora.policy.paths import (
    is_hidden_attributes,
    is_link_attributes,
    is_windows_device_name,
    is_within,
    require_supported_platform,
    same_path,
)

_READ_CHUNK = 64 * 1024
_OPEN_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_BINARY", 0)
    | getattr(os, "O_NOINHERIT", 0)
    | getattr(os, "O_CLOEXEC", 0)
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_NOCTTY", 0)
)
_UTF8_BOM = b"\xef\xbb\xbf"


class SkipReason(StrEnum):
    HIDDEN = "hidden"
    DENIED = "denied"
    LINK = "link"
    HARD_LINK = "hard_link"
    INVALID_NAME = "invalid_name"
    NOT_REGULAR = "not_regular"
    UNREADABLE = "unreadable"
    TOO_LARGE = "too_large"
    NOT_TEXT = "not_text"
    """Binary content or invalid UTF-8."""
    CHANGED = "changed"
    """The file changed, moved or disappeared after it was checked."""
    OUTSIDE_ROOT = "outside_root"


class FileSkipped(Exception):
    """The file cannot be read under the policy."""

    def __init__(self, reason: SkipReason) -> None:
        super().__init__(reason.value)
        self.reason = reason


@dataclass(frozen=True)
class FileEntry:
    """A regular file found inside an approved folder, with the identity it had when checked."""

    path: Path
    root: Path
    size_bytes: int
    modified_ns: int
    device: int
    inode: int

    @property
    def name(self) -> str:
        return self.path.name


@dataclass(frozen=True)
class UnavailableFolder:
    """An approved folder that is not searched, and why."""

    folder: str
    reason: str


@dataclass
class ScanResult:
    entries: list[FileEntry] = field(default_factory=list)
    skipped: Counter[SkipReason] = field(default_factory=Counter)
    truncated: bool = False
    """The limit on entries examined was reached."""
    timed_out: bool = False


class FilePolicy:
    """Access to the files inside a set of approved folders."""

    def __init__(
        self, folders: Sequence[str], *, monotonic: Callable[[], float] = time.monotonic
    ) -> None:
        require_supported_platform()
        self._monotonic = monotonic
        valid: list[Path] = []
        unavailable: list[UnavailableFolder] = []
        for folder in folders:
            try:
                real = validate_folder(folder)
            except FolderRefused as e:
                unavailable.append(UnavailableFolder(folder, e.reason.value))
                continue
            if not same_path(real, Path(folder)):
                # The folder now resolves somewhere else, e.g. a parent became a link.
                unavailable.append(UnavailableFolder(folder, "moved"))
                continue
            valid.append(real)
        self.roots: tuple[Path, ...] = _outermost(valid)
        self.unavailable: tuple[UnavailableFolder, ...] = tuple(unavailable)

    def scan(self, *, max_entries: int, deadline: float | None = None) -> ScanResult:
        """List the regular files in every approved folder.

        Stops after examining ``max_entries`` names or when ``deadline`` (a value of the
        monotonic clock) passes, and says so in the result.
        """
        result = ScanResult()
        examined = 0
        for root in self.roots:
            stack = [root]
            while stack:
                directory = stack.pop()
                remaining = max_entries - examined
                try:
                    with os.scandir(directory) as iterator:
                        children = list(itertools.islice(iterator, remaining + 1))
                except OSError:
                    result.skipped[SkipReason.UNREADABLE] += 1
                    continue
                subdirectories: list[Path] = []
                for child in sorted(children, key=lambda c: c.name):
                    if examined >= max_entries:
                        result.truncated = True
                        return result
                    if deadline is not None and self._monotonic() >= deadline:
                        result.timed_out = True
                        return result
                    examined += 1
                    outcome = _classify(Path(child.path), root)
                    if isinstance(outcome, SkipReason):
                        result.skipped[outcome] += 1
                    elif isinstance(outcome, FileEntry):
                        result.entries.append(outcome)
                    else:
                        subdirectories.append(outcome)
                stack.extend(reversed(subdirectories))
        return result

    def read_text(self, entry: FileEntry, *, max_bytes: int) -> str:
        """Return the file's text, or raise :class:`FileSkipped`.

        The file must still be the regular file that was checked during the scan. Content
        larger than ``max_bytes``, binary content and invalid UTF-8 are refused.
        """
        self._check_location(entry)
        try:
            before = os.lstat(entry.path)
        except FileNotFoundError:
            raise FileSkipped(SkipReason.CHANGED) from None
        except OSError:
            raise FileSkipped(SkipReason.UNREADABLE) from None
        _check_identity(before, entry)

        try:
            fd = os.open(entry.path, _OPEN_FLAGS)
        except FileNotFoundError:
            raise FileSkipped(SkipReason.CHANGED) from None
        except OSError:
            # Includes ELOOP: the path became a symbolic link after the check.
            raise FileSkipped(SkipReason.UNREADABLE) from None
        try:
            _check_identity(os.fstat(fd), entry)
            data = _read_limited(fd, max_bytes)
        finally:
            os.close(fd)
        return _decode(data)

    def _check_location(self, entry: FileEntry) -> None:
        path = entry.path
        if (
            not path.is_absolute()
            or ".." in path.parts
            or not any(same_path(entry.root, root) for root in self.roots)
            or not is_within(path, entry.root)
            or same_path(path, entry.root)
        ):
            raise FileSkipped(SkipReason.OUTSIDE_ROOT)


def _outermost(roots: list[Path]) -> tuple[Path, ...]:
    """Drop duplicates and folders inside other approved folders, keeping config order."""
    kept: list[Path] = []
    for root in roots:
        inside_another = any(
            is_within(root, other) and not same_path(root, other) for other in roots
        )
        duplicate = any(same_path(root, k) for k in kept)
        if not inside_another and not duplicate:
            kept.append(root)
    return tuple(kept)


def _classify(path: Path, root: Path) -> SkipReason | FileEntry | Path:
    """Decide what to do with one name found while walking: skip it, a file, or a folder."""
    name = path.name
    if not is_within(path, root):
        return SkipReason.OUTSIDE_ROOT
    if sys.platform == "win32" and (":" in name or is_windows_device_name(name)):
        return SkipReason.INVALID_NAME
    if is_denied(name):
        return SkipReason.DENIED
    if name.startswith("."):
        return SkipReason.HIDDEN
    try:
        # os.lstat, not DirEntry.stat: on Windows only os.lstat fills in st_nlink and st_ino.
        st = os.lstat(path)
    except OSError:
        return SkipReason.UNREADABLE
    if is_link_attributes(st):
        return SkipReason.LINK
    if is_hidden_attributes(st):
        return SkipReason.HIDDEN
    if stat.S_ISDIR(st.st_mode):
        return path
    if not stat.S_ISREG(st.st_mode):
        return SkipReason.NOT_REGULAR
    if st.st_nlink > 1:
        return SkipReason.HARD_LINK
    return FileEntry(
        path=path,
        root=root,
        size_bytes=st.st_size,
        modified_ns=st.st_mtime_ns,
        device=st.st_dev,
        inode=st.st_ino,
    )


def _check_identity(st: os.stat_result, entry: FileEntry) -> None:
    if is_link_attributes(st):
        raise FileSkipped(SkipReason.LINK)
    if not stat.S_ISREG(st.st_mode):
        raise FileSkipped(SkipReason.NOT_REGULAR)
    if st.st_nlink > 1:
        raise FileSkipped(SkipReason.HARD_LINK)
    if (st.st_dev, st.st_ino) != (entry.device, entry.inode):
        raise FileSkipped(SkipReason.CHANGED)


def _read_limited(fd: int, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = os.read(fd, min(_READ_CHUNK, max_bytes + 1 - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
        if total > max_bytes:
            raise FileSkipped(SkipReason.TOO_LARGE)
    return b"".join(chunks)


def _decode(data: bytes) -> str:
    if b"\x00" in data:
        raise FileSkipped(SkipReason.NOT_TEXT)
    if data.startswith(_UTF8_BOM):
        data = data[len(_UTF8_BOM) :]
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise FileSkipped(SkipReason.NOT_TEXT) from None
