"""Names that are never searched or read, because they commonly hold secrets.

Matching is case-insensitive on every platform and applies to file and folder names alike, so
a ``.ssh`` folder is skipped along with everything inside it. The list will not catch every
secret; see SECURITY.md.
"""

from fnmatch import fnmatchcase

DENIED_PATTERNS: tuple[str, ...] = (
    # Environment and credential files
    ".env",
    ".env.*",
    "*.env",
    ".netrc",
    "_netrc",
    ".git-credentials",
    ".npmrc",
    ".pypirc",
    ".pgpass",
    "credentials",
    "credentials.*",
    # Key and certificate stores
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    "*.kdbx",
    "*.gpg",
    "*.asc",
    "*.ovpn",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    # Folders that hold keys and tokens
    ".ssh",
    ".gnupg",
    ".aws",
    ".azure",
    ".kube",
    ".docker",
)


def is_denied(name: str) -> bool:
    """True if a file or folder name matches the deny list."""
    lowered = name.lower()
    return any(fnmatchcase(lowered, pattern) for pattern in DENIED_PATTERNS)
