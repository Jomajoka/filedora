"""Rules for which folders a user may approve.

Only the user can approve folders, through the CLI. A folder is refused if it is a filesystem or
drive root, the home folder or anything containing it, a network path, a system folder or
anything inside one, or if it is itself a link or junction. Checks fail closed: if a rule cannot
be checked, the folder is refused. A path that is not valid Unicode is refused too, because it
cannot be saved in the config or printed.
"""

import os
import re
import sys
from enum import StrEnum
from pathlib import Path, PureWindowsPath

from filedora.policy.paths import (
    UnsupportedPlatformError,
    is_link_or_reparse_point,
    is_valid_unicode,
    is_windows_device_name,
    is_within,
    normalized_parts,
    require_supported_platform,
)

# Linux filesystem types that mean the data lives on another machine.
_NETWORK_FILESYSTEMS = frozenset(
    {
        "nfs",
        "nfs4",
        "cifs",
        "smb3",
        "smbfs",
        "afs",
        "ceph",
        "glusterfs",
        "9p",
        "davfs",
        "fuse.sshfs",
        "fuse.davfs2",
        "fuse.rclone",
        "fuse.glusterfs",
        "fuse.cephfs",
    }
)

_WINDOWS_DRIVE_REMOTE = 4
_NOT_UNICODE = "the path has a name that is not valid Unicode; rename it first"


class RefusalReason(StrEnum):
    INVALID = "invalid"
    NOT_FOUND = "not_found"
    NOT_A_DIRECTORY = "not_a_directory"
    LINK = "link"
    ROOT = "root"
    NETWORK = "network"
    SYSTEM = "system"
    HOME = "home"
    UNSUPPORTED_PLATFORM = "unsupported_platform"


class FolderRefused(Exception):
    """The folder may not be approved."""

    def __init__(self, reason: RefusalReason, message: str) -> None:
        super().__init__(message)
        self.reason = reason


def validate_folder(raw: str) -> Path:
    """Check that ``raw`` names a folder the user may approve, and return its real path.

    Raises :class:`FolderRefused` if any rule fails.
    """
    try:
        require_supported_platform()
    except UnsupportedPlatformError as e:
        raise FolderRefused(RefusalReason.UNSUPPORTED_PLATFORM, str(e)) from None
    if not raw.strip():
        raise FolderRefused(RefusalReason.INVALID, "the path is empty")
    if raw.startswith(("\\\\", "//")):
        raise FolderRefused(RefusalReason.NETWORK, "network and device paths are not allowed")
    if "\x00" in raw:
        raise FolderRefused(RefusalReason.INVALID, "the path contains a null character")
    if not is_valid_unicode(raw):
        raise FolderRefused(RefusalReason.INVALID, _NOT_UNICODE)
    if sys.platform == "win32":
        _check_windows_names(raw)

    given = Path(os.path.abspath(os.path.expanduser(raw)))
    try:
        if is_link_or_reparse_point(given):
            raise FolderRefused(RefusalReason.LINK, "the folder is a link or junction")
        real = given.resolve(strict=True)
    except FileNotFoundError:
        raise FolderRefused(RefusalReason.NOT_FOUND, "the folder does not exist") from None
    except OSError:
        raise FolderRefused(RefusalReason.NOT_FOUND, "the folder cannot be accessed") from None

    if not is_valid_unicode(str(real)):
        # The name typed was fine, but the real path has a name that is not.
        raise FolderRefused(RefusalReason.INVALID, _NOT_UNICODE)
    if not real.is_dir():
        raise FolderRefused(RefusalReason.NOT_A_DIRECTORY, "the path is not a folder")
    if is_link_or_reparse_point(real):
        raise FolderRefused(RefusalReason.LINK, "the folder is a link or junction")
    if real.parent == real:
        raise FolderRefused(RefusalReason.ROOT, "a whole drive or filesystem root is not allowed")
    if _is_network_path(given) or _is_network_path(real):
        raise FolderRefused(RefusalReason.NETWORK, "folders on network drives are not allowed")
    for system_dir in system_directories():
        if is_within(real, system_dir):
            raise FolderRefused(RefusalReason.SYSTEM, "system folders are not allowed")
    home = Path.home().resolve()
    if is_within(home, real):
        raise FolderRefused(
            RefusalReason.HOME,
            "the home folder, or a folder containing it, is not allowed; "
            "approve a folder inside it",
        )
    return real


def matches_approved(raw: str, approved: str) -> bool:
    """True if ``raw`` names the approved folder ``approved``.

    Works even if the folder no longer exists, so a stale folder can always be revoked.
    """
    approved_parts = normalized_parts(Path(approved))
    lexical = Path(os.path.abspath(os.path.expanduser(raw)))
    if normalized_parts(lexical) == approved_parts:
        return True
    try:
        resolved = lexical.resolve(strict=False)
    except OSError:
        return False
    return normalized_parts(resolved) == approved_parts


def system_directories() -> tuple[Path, ...]:
    """Folders that, along with everything inside them, may never be approved."""
    if sys.platform == "win32":
        env = os.environ  # keys are upper-case on Windows
        drive = env.get("SYSTEMDRIVE", "C:") + "\\"
        candidates = [
            env.get("SYSTEMROOT", drive + "Windows"),
            env.get("PROGRAMFILES", drive + "Program Files"),
            env.get("PROGRAMFILES(X86)", drive + "Program Files (x86)"),
            env.get("PROGRAMW6432", ""),
            env.get("PROGRAMDATA", drive + "PROGRAMDATA"),
            drive + "$Recycle.Bin",
            drive + "System Volume Information",
            drive + "Recovery",
            drive + "PerfLogs",
        ]
    else:
        candidates = [
            "/bin",
            "/boot",
            "/dev",
            "/etc",
            "/lib",
            "/lib32",
            "/lib64",
            "/libx32",
            "/lost+found",
            "/opt",
            "/proc",
            "/root",
            "/run",
            "/sbin",
            "/snap",
            "/srv",
            "/sys",
            "/usr",
            "/var",
        ]
    paths: list[Path] = []
    for candidate in candidates:
        if candidate:
            paths.append(Path(candidate))
            paths.append(Path(os.path.realpath(candidate)))
    return tuple(paths)


def _check_windows_names(raw: str) -> None:
    parts = PureWindowsPath(raw).parts
    drive = PureWindowsPath(raw).drive
    for part in parts:
        if part in (drive, drive + "\\", "\\"):
            continue
        if ":" in part:
            raise FolderRefused(RefusalReason.INVALID, "alternate data streams are not allowed")
        if is_windows_device_name(part):
            raise FolderRefused(RefusalReason.INVALID, "Windows device names are not allowed")


def _is_network_path(path: Path) -> bool:
    if sys.platform == "win32":
        if path.drive.startswith("\\\\"):
            return True
        if not path.drive:
            return False
        return _windows_drive_type(path.drive + "\\") == _WINDOWS_DRIVE_REMOTE
    if sys.platform == "linux":
        try:
            text = _read_mountinfo()
        except OSError:
            # Fail closed: without mount information we cannot rule out a network mount.
            raise FolderRefused(
                RefusalReason.NETWORK, "could not check whether the folder is on a network drive"
            ) from None
        return network_filesystem_for(path, text) is not None
    return False


def _windows_drive_type(root: str) -> int:
    if sys.platform == "win32":
        import ctypes

        return int(ctypes.windll.kernel32.GetDriveTypeW(root))
    return 0  # pragma: no cover


def _read_mountinfo() -> str:
    with open("/proc/self/mountinfo", encoding="utf-8", errors="replace") as f:
        return f.read()


_OCTAL_ESCAPE = re.compile(r"\\([0-7]{3})")


def network_filesystem_for(path: Path, mountinfo: str) -> str | None:
    """Return the network filesystem type ``path`` lives on, or ``None`` if it is local.

    ``mountinfo`` is the text of ``/proc/self/mountinfo``. The mount whose mount point is the
    longest match for ``path`` decides.
    """
    best: tuple[int, str] | None = None
    for line in mountinfo.splitlines():
        fields = line.split()
        if len(fields) < 10 or "-" not in fields[6:]:
            continue
        separator = fields.index("-", 6)
        mount_point = Path(_OCTAL_ESCAPE.sub(lambda m: chr(int(m.group(1), 8)), fields[4]))
        fs_type = fields[separator + 1]
        if is_within(path, mount_point):
            depth = len(mount_point.parts)
            if best is None or depth >= best[0]:
                best = (depth, fs_type)
    if best is not None and best[1] in _NETWORK_FILESYSTEMS:
        return best[1]
    return None
