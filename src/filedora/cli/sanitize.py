"""Make untrusted text safe to show in a terminal.

File names, snippets, model notes and error messages can contain terminal escape sequences or
other control characters that could rewrite the screen or hide text. Everything the CLI prints
from those sources goes through :func:`sanitize`.
"""

import re

# C0 controls (includes ESC, newline and tab), DEL, C1 controls, and Unicode bidirectional
# formatting characters that can reorder how text appears.
# Written as escapes so no invisible character appears in the source.
_UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def sanitize(text: str) -> str:
    """Replace each unsafe character with a visible escape such as ``\\u001b``."""
    return _UNSAFE.sub(lambda m: f"\\u{ord(m.group()):04x}", text)
