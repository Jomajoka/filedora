"""All access to files inside approved folders.

Nothing else in FileDora lists approved folders or opens files in them. Everything here treats
file names and contents as untrusted:

- Approved folders are rechecked against the folder rules every time a policy is created, so a
  hand-edited config cannot widen access.
- Walking never follows symbolic links, junctions or other reparse points, and skips hidden
  files, denied names, names that are not valid Unicode, files with more than one hard link and
  anything that is not a regular file or folder.
- Reading rechecks the file immediately before opening it, opens it read-only, then confirms the
  opened file is the same regular file that was checked. The size limit is enforced while
  reading, not only from earlier metadata.

Folders below an approved folder can be swapped for links after they were checked. On Linux,
every folder is therefore opened one component at a time from the approved folder, refusing
links at each step (``O_NOFOLLOW`` with ``dir_fd``), so a swapped folder cannot be entered at
all. File identity alone is not enough there: Linux reuses a deleted file's inode number at
once. Windows has no ``dir_fd``; there, each folder on the path is rechecked just before use,
and file IDs include a sequence number that changes when an ID is reused.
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
    is_valid_unicode,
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
_DIR_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_DIRECTORY", 0)
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_CLOEXEC", 0)
)
# Open folders component by component from the approved folder (Linux).
_USE_DIR_FD = (
    sys.platform != "win32"
    and os.open in os.supports_dir_fd
    and os.stat in os.supports_dir_fd
    and os.scandir in os.supports_fd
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
    """The file or a folder above it changed, moved or disappeared after it was checked."""
    ENCRYPTED = "encrypted"
    """A PDF that needs a password, or a kind of encryption FileDora cannot open."""
    NO_TEXT = "no_text"
    """A PDF with no text, such as scanned pages."""
    PARSE_FAILED = "parse_failed"
    """A PDF that could not be read: malformed, or the PDF worker failed."""
    TIME_LIMIT = "time_limit"
    """A PDF that took too long, or the question's time for PDFs ran out."""
    OUTSIDE_ROOT = "outside_root"


SAFETY_SKIPS = frozenset(
    {
        SkipReason.HIDDEN,
        SkipReason.DENIED,
        SkipReason.LINK,
        SkipReason.HARD_LINK,
        SkipReason.INVALID_NAME,
        SkipReason.NOT_REGULAR,
        SkipReason.OUTSIDE_ROOT,
    }
)
"""Skipped on purpose by the safety rules. Every other reason means a file was missed."""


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
        self._root_ids: dict[str, tuple[int, int]] = {}
        for folder in folders:
            try:
                real = validate_folder(folder)
                st = os.lstat(real)
            except FolderRefused as e:
                unavailable.append(UnavailableFolder(folder, e.reason.value))
                continue
            except OSError:
                unavailable.append(UnavailableFolder(folder, "not_found"))
                continue
            if not same_path(real, Path(folder)):
                # The folder now resolves somewhere else, e.g. a parent became a link.
                unavailable.append(UnavailableFolder(folder, "moved"))
                continue
            valid.append(real)
            self._root_ids[_key(real)] = (st.st_dev, st.st_ino)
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
            stack: list[tuple[str, ...]] = [()]
            while stack:
                parts = stack.pop()
                directory = root.joinpath(*parts)
                remaining = max_entries - examined
                dir_fd: int | None = None
                try:
                    if _USE_DIR_FD:
                        dir_fd = self._open_folder(root, parts)
                        listing: int | Path = dir_fd
                    else:
                        self._check_folder_chain(root, parts)
                        listing = directory
                    with os.scandir(listing) as iterator:
                        names = sorted(c.name for c in itertools.islice(iterator, remaining + 1))
                except FileSkipped as e:
                    if dir_fd is not None:
                        os.close(dir_fd)
                    result.skipped[e.reason] += 1
                    continue
                except OSError:
                    if dir_fd is not None:
                        os.close(dir_fd)
                    result.skipped[SkipReason.UNREADABLE] += 1
                    continue

                subfolders: list[tuple[str, ...]] = []
                lstat = _lstat_in(dir_fd, directory)
                try:
                    for name in names:
                        if examined >= max_entries:
                            result.truncated = True
                            return result
                        if deadline is not None and self._monotonic() >= deadline:
                            result.timed_out = True
                            return result
                        examined += 1
                        outcome = _classify(directory / name, root, lstat)
                        if isinstance(outcome, SkipReason):
                            result.skipped[outcome] += 1
                        elif isinstance(outcome, FileEntry):
                            result.entries.append(outcome)
                        else:
                            subfolders.append((*parts, name))
                finally:
                    if dir_fd is not None:
                        os.close(dir_fd)
                stack.extend(reversed(subfolders))
        return result

    def read_text(self, entry: FileEntry, *, max_bytes: int) -> str:
        """Return the file's text, or raise :class:`FileSkipped`.

        The file must still be the regular file that was checked during the scan. Content
        larger than ``max_bytes``, binary content and invalid UTF-8 are refused.
        """
        return _decode(self.read_bytes(entry, max_bytes=max_bytes))

    def read_bytes(self, entry: FileEntry, *, max_bytes: int) -> bytes:
        """Return the file's content undecoded (for PDFs), or raise :class:`FileSkipped`.

        Applies every check of :meth:`read_text`: the file must still be the regular file that
        was checked during the scan, and content larger than ``max_bytes`` is refused.
        """
        self._check_location(entry)
        relative = entry.path.parts[len(entry.root.parts) :]
        folder_parts, name = relative[:-1], relative[-1]

        if _USE_DIR_FD:
            dir_fd = self._open_folder(entry.root, folder_parts)
            try:
                fd = _open_checked(
                    entry,
                    lambda: os.stat(name, dir_fd=dir_fd, follow_symlinks=False),
                    lambda: os.open(name, _OPEN_FLAGS, dir_fd=dir_fd),
                )
            finally:
                os.close(dir_fd)
        else:
            self._check_folder_chain(entry.root, folder_parts)
            fd = _open_checked(
                entry, lambda: os.lstat(entry.path), lambda: os.open(entry.path, _OPEN_FLAGS)
            )
        try:
            _check_identity(os.fstat(fd), entry)
            return _read_limited(fd, max_bytes)
        finally:
            os.close(fd)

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

    def _root_id(self, root: Path) -> tuple[int, int]:
        try:
            return self._root_ids[_key(root)]
        except KeyError:
            raise FileSkipped(SkipReason.OUTSIDE_ROOT) from None

    def _open_folder(self, root: Path, parts: tuple[str, ...]) -> int:
        """Open ``root/parts`` without following a link at any step (Linux).

        Returns a folder descriptor the caller must close. Raises :class:`FileSkipped`.
        """
        expected = self._root_id(root)
        try:
            fd = os.open(root, _DIR_FLAGS)
        except OSError as e:
            raise FileSkipped(_folder_error(e)) from None
        try:
            st = os.fstat(fd)
            if (st.st_dev, st.st_ino) != expected:
                raise FileSkipped(SkipReason.CHANGED)
            for part in parts:
                try:
                    child = os.open(part, _DIR_FLAGS, dir_fd=fd)
                except OSError as e:
                    raise FileSkipped(_folder_error(e)) from None
                os.close(fd)
                fd = child
        except BaseException:
            os.close(fd)
            raise
        return fd

    def _check_folder_chain(self, root: Path, parts: tuple[str, ...]) -> None:
        """Recheck that the approved folder and each folder below it are still real folders."""
        expected = self._root_id(root)
        current = root
        for index in range(len(parts) + 1):
            if index:
                current = current / parts[index - 1]
            try:
                st = os.lstat(current)
            except OSError as e:
                raise FileSkipped(_folder_error(e)) from None
            if is_link_attributes(st) or not stat.S_ISDIR(st.st_mode):
                raise FileSkipped(SkipReason.CHANGED)
            if index == 0 and (st.st_dev, st.st_ino) != expected:
                raise FileSkipped(SkipReason.CHANGED)


def _key(root: Path) -> str:
    return os.path.normcase(str(root))


def _folder_error(error: OSError) -> SkipReason:
    if isinstance(error, PermissionError):
        return SkipReason.UNREADABLE
    # ENOENT: gone; ELOOP or ENOTDIR: replaced by a link or a file after it was checked.
    return SkipReason.CHANGED


def _lstat_in(dir_fd: int | None, directory: Path) -> Callable[[str], os.stat_result]:
    if dir_fd is not None:
        return lambda name: os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    # os.lstat, not DirEntry.stat: on Windows only os.lstat fills in st_nlink and st_ino.
    return lambda name: os.lstat(directory / name)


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


def _classify(
    path: Path, root: Path, lstat: Callable[[str], os.stat_result] | None = None
) -> SkipReason | FileEntry | Path:
    """Decide what to do with one name found while walking: skip it, a file, or a folder."""
    name = path.name
    if not is_within(path, root):
        return SkipReason.OUTSIDE_ROOT
    if sys.platform == "win32" and (":" in name or is_windows_device_name(name)):
        return SkipReason.INVALID_NAME
    if not is_valid_unicode(name):
        return SkipReason.INVALID_NAME
    if is_denied(name):
        return SkipReason.DENIED
    if name.startswith("."):
        return SkipReason.HIDDEN
    try:
        st = lstat(name) if lstat is not None else os.lstat(path)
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


def _open_checked(
    entry: FileEntry,
    lstat: Callable[[], os.stat_result],
    open_file: Callable[[], int],
) -> int:
    """Recheck the file, then open it. Returns a descriptor the caller must close."""
    try:
        before = lstat()
    except FileNotFoundError:
        raise FileSkipped(SkipReason.CHANGED) from None
    except OSError:
        raise FileSkipped(SkipReason.UNREADABLE) from None
    _check_identity(before, entry)
    try:
        return open_file()
    except FileNotFoundError:
        raise FileSkipped(SkipReason.CHANGED) from None
    except OSError:
        # Includes ELOOP: the file became a symbolic link after the check.
        raise FileSkipped(SkipReason.UNREADABLE) from None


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
