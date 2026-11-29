"""Path helpers shared by the policy modules.

Paths are compared by their components, never as strings, so ``Notes-private`` is not treated as
being inside ``Notes``. On Windows, comparison follows the operating system's case-insensitive
rules via :func:`os.path.normcase`.
"""

import os
import stat
from pathlib import PurePath

# Windows: the file is a symbolic link, junction or other reparse point.
FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def normalized_parts(path: PurePath) -> tuple[str, ...]:
    """Return the path's components, normalized for comparison on this operating system."""
    return tuple(os.path.normcase(part) for part in path.parts)


def same_path(a: PurePath, b: PurePath) -> bool:
    """True if both paths name the same location (lexically; neither is resolved)."""
    return normalized_parts(a) == normalized_parts(b)


def is_within(child: PurePath, parent: PurePath) -> bool:
    """True if ``child`` is ``parent`` or lies below it, comparing whole components."""
    child_parts = normalized_parts(child)
    parent_parts = normalized_parts(parent)
    return child_parts[: len(parent_parts)] == parent_parts


def is_link_or_reparse_point(path: str | os.PathLike[str]) -> bool:
    """True if the path itself (not its target) is a symbolic link, junction or reparse point.

    Raises ``OSError`` if the path cannot be examined.
    """
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode):
        return True
    attributes: int = getattr(st, "st_file_attributes", 0)
    return bool(attributes & FILE_ATTRIBUTE_REPARSE_POINT)
