"""Make untrusted text safe to show in a terminal.

File names, snippets, model notes and error messages can contain terminal escape sequences or
other control characters that could rewrite the screen or hide text. Everything the CLI prints
from those sources goes through :func:`sanitize`.
"""

import re

# Replaced with a visible escape:
# - C0 controls (includes ESC, newline and tab), DEL and C1 controls;
# - the soft hyphen, zero-width and invisible format characters, and the byte order mark, which
#   can hide or join text;
# - line and paragraph separators, which some terminals show as a line break;
# - Unicode bidirectional formatting characters, which can reorder how text appears;
# - lone surrogates, which a file name with invalid bytes can contain and which cannot be
#   printed to a UTF-8 terminal.
# Written as escapes so no invisible character appears in the source.
_UNSAFE = re.compile(
    "[\x00-\x1f\x7f-\x9f\u00ad\u061c\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff\ud800-\udfff]"
)


def sanitize(text: str) -> str:
    """Replace each unsafe character with a visible escape such as ``\\u001b``."""
    return _UNSAFE.sub(lambda m: f"\\u{ord(m.group()):04x}", text)
