"""Helpers for building dummy file trees in tests.

Link tests must not be skipped silently on CI. When ``FILEDORA_REQUIRE_LINK_TESTS=1`` is set (as
it is in CI), a machine that cannot create a link makes the test fail instead of skip.
"""

import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

REQUIRE_LINK_TESTS_ENV = "FILEDORA_REQUIRE_LINK_TESTS"


def _cannot(what: str, error: OSError) -> None:
    message = f"cannot create {what} on this machine: {error}"
    if os.environ.get(REQUIRE_LINK_TESTS_ENV) == "1":
        pytest.fail(message)
    pytest.skip(message)


def make_symlink(link: Path, target: Path) -> Path:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError as e:
        _cannot("a symbolic link", e)
    return link


def make_junction(link: Path, target: Path) -> Path:
    """Create a Windows directory junction. Only call on Windows."""
    if sys.platform != "win32":
        pytest.fail("junctions only exist on Windows")
    import _winapi

    try:
        _winapi.CreateJunction(str(target), str(link))
    except OSError as e:
        _cannot("a junction", e)
    return link


def make_tree(root: Path, files: dict[str, str]) -> Path:
    """Create files under ``root`` from a mapping of relative path to text."""
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def set_modified(path: Path, when: datetime) -> Path:
    """Set a file's modified time (Git does not keep them). ``when`` must have a timezone."""
    if when.tzinfo is None:
        raise ValueError("give set_modified a time with a timezone")
    timestamp = when.timestamp()
    os.utime(path, (timestamp, timestamp))
    return path
