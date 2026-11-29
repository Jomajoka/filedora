"""The deny list of sensitive names."""

import pytest

from filedora.policy.denylist import is_denied


@pytest.mark.parametrize(
    "name",
    [".env", ".ENV", ".env.production", "id_rsa", "ID_RSA.PUB", "site.pem", "a.Key", ".ssh"],
)
def test_denied(name: str) -> None:
    assert is_denied(name)


@pytest.mark.parametrize(
    "name", ["notes.md", "environment.txt", "keyboard.md", "monkey.txt", "ssh-notes.md", "envy"]
)
def test_not_denied(name: str) -> None:
    assert not is_denied(name)
