"""Make untrusted text safe to show in a terminal.

File names, snippets, model notes and error messages can contain terminal escape sequences or
other control characters that could rewrite the screen or hide text. Everything the CLI prints
from those sources goes through :func:`sanitize`.
"""

import unicodedata

# Replaced with a visible escape, decided by Unicode category so new characters in later Unicode
# versions are covered without editing a list:
# - Cc: C0 controls (includes ESC, newline and tab), DEL and C1 controls;
# - Cf: invisible format characters, which can hide, join or reorder text: the soft hyphen,
#   zero-width characters, the byte order mark, bidirectional controls and tag characters;
# - Cs: lone surrogates, which a file name with invalid bytes can contain and which cannot be
#   printed to a UTF-8 terminal;
# - Zl and Zp: line and paragraph separators, which some terminals show as a line break.
# Spaces (Zs) are kept.
_UNSAFE_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})
# Blocks escaped whole, unassigned code points included, because terminals show them as
# nothing: invisible operators and deprecated format characters, and tag characters, which can
# spell out hidden text.
_ALWAYS_UNSAFE_BLOCKS = (range(0x2060, 0x2070), range(0xE0000, 0xE0080))


def sanitize(text: str) -> str:
    """Replace each unsafe character with a visible escape such as ``\\u001b``.

    Characters above U+FFFF get eight digits (``\\U000e0041``), so an escape is never
    read as a shorter one followed by a digit.
    """
    # Every unsafe character is also unprintable to str.isprintable, so most text returns here.
    if text.isprintable():
        return text
    return "".join(_escape(char) if _is_unsafe(char) else char for char in text)


def _is_unsafe(char: str) -> bool:
    if unicodedata.category(char) in _UNSAFE_CATEGORIES:
        return True
    code_point = ord(char)
    return any(code_point in block for block in _ALWAYS_UNSAFE_BLOCKS)


def _escape(char: str) -> str:
    code_point = ord(char)
    if code_point > 0xFFFF:
        return f"\\U{code_point:08x}"
    return f"\\u{code_point:04x}"
