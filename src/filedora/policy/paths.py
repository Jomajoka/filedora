"""Path helpers shared by the policy modules.

Paths are compared by their components, never as strings, so ``Notes-private`` is not treated as
being inside ``Notes``. On Windows, comparison follows the operating system's case-insensitive
rules via :func:`os.path.normcase`.
"""

import os
import stat
import sys
from pathlib import PurePath

# Windows file attributes.
FILE_ATTRIBUTE_HIDDEN = 0x2
FILE_ATTRIBUTE_SYSTEM = 0x4
FILE_ATTRIBUTE_REPARSE_POINT = 0x400  # symbolic link, junction or other reparse point

SUPPORTED_PLATFORMS = ("win32", "linux")

# Windows reserved device names. They are reserved with any extension, too ("NUL.txt").
_WINDOWS_DEVICE_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"{prefix}{n}" for prefix in ("COM", "LPT") for n in "123456789¹²³"}
)


class UnsupportedPlatformError(Exception):
    """FileDora's safety checks are only implemented for Windows and Linux."""


def require_supported_platform() -> None:
    """Fail closed on operating systems whose safety rules are not implemented."""
    if sys.platform not in SUPPORTED_PLATFORMS:
        raise UnsupportedPlatformError(
            f"this operating system ({sys.platform}) is not supported yet; "
            "FileDora supports Windows and Linux"
        )


def normalized_parts(path: PurePath) -> tuple[str, ...]:
    """Return the path's components, normalized for comparison on this operating system."""
    return tuple(os.path.normcase(part) for part in path.parts)


def same_path(a: PurePath, b: PurePath) -> bool:
    """True if both paths name the same location (lexically; neither is resolved)."""
    if len(a.parts) != len(b.parts):
        return False
    return a.parts == b.parts or normalized_parts(a) == normalized_parts(b)


def is_within(child: PurePath, parent: PurePath) -> bool:
    """True if ``child`` is ``parent`` or lies below it, comparing whole components."""
    if child.parts[: len(parent.parts)] == parent.parts:
        return True
    child_parts = normalized_parts(child)
    parent_parts = normalized_parts(parent)
    return child_parts[: len(parent_parts)] == parent_parts


def is_valid_unicode(text: str) -> bool:
    """False if ``text`` holds a lone surrogate, so it cannot be printed or saved as UTF-8.

    Python gives a Linux name with invalid UTF-8 bytes, or an NTFS name with an unpaired
    surrogate, as a str containing lone surrogates.
    """
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def is_windows_device_name(name: str) -> bool:
    """True if ``name`` is a reserved Windows device name such as ``CON`` or ``nul.txt``."""
    stem = name.rstrip(" .").split(".", 1)[0].rstrip(" ").upper()
    return stem in _WINDOWS_DEVICE_NAMES


def is_link_attributes(st: os.stat_result) -> bool:
    """True if a stat result (from ``lstat``) describes a link, junction or reparse point."""
    if stat.S_ISLNK(st.st_mode):
        return True
    attributes: int = getattr(st, "st_file_attributes", 0)
    return bool(attributes & FILE_ATTRIBUTE_REPARSE_POINT)


def is_hidden_attributes(st: os.stat_result) -> bool:
    """True if a stat result has the Windows hidden or system attribute."""
    attributes: int = getattr(st, "st_file_attributes", 0)
    return bool(attributes & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM))


def is_link_or_reparse_point(path: str | os.PathLike[str]) -> bool:
    """True if the path itself (not its target) is a symbolic link, junction or reparse point.

    Raises ``OSError`` if the path cannot be examined.
    """
    return is_link_attributes(os.lstat(path))
