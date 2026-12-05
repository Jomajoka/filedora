"""The connection to a local Ollama server.

This is the only module that opens network connections. The rules:

- The address must be ``http://`` with a literal loopback IP and a port, such as
  ``http://127.0.0.1:11434``. A host name, even ``localhost``, is refused, because name lookup
  could point it somewhere else. The address is checked before any connection is made.
- Redirects are never followed, and proxy settings from the environment are ignored
  (``trust_env=False``), so a request can only go to that address.
- Replies are read up to :data:`MAX_RESPONSE_BYTES` and must be JSON objects.
- A model is used only if Ollama lists it as installed, nothing marks it as remote (Ollama's
  cloud models carry ``remote_host`` or ``remote_model``), and it reports tool calling.

Error messages never include what the server sent back.
"""

import ipaddress
import json
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Self
from urllib.parse import urlsplit

import httpx

from filedora.models.base import ModelError, ModelRefused, ModelTimeout

MAX_RESPONSE_BYTES = 4 * 1024 * 1024
METADATA_TIMEOUT_SECONDS = 10.0
_LOOPBACK_HINT = "Use a loopback address with a port, such as http://127.0.0.1:11434."


@dataclass(frozen=True)
class LocalModel:
    """A model that passed the local-only checks."""

    name: str
    digest: str
    capabilities: tuple[str, ...]


def parse_base_url(url: str) -> str:
    """Return ``url`` in a normal form, or raise :class:`ModelRefused`."""
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        raise ModelRefused(f"The Ollama address is not a valid URL. {_LOOPBACK_HINT}") from None
    if parts.scheme.lower() != "http":
        raise ModelRefused(f"The Ollama address must start with http://. {_LOOPBACK_HINT}")
    if parts.username is not None or parts.password is not None:
        raise ModelRefused("The Ollama address must not contain a user name or password.")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ModelRefused(f"The Ollama address must not have a path or query. {_LOOPBACK_HINT}")
    host = parts.hostname or ""
    if host == "localhost":
        raise ModelRefused("Use 127.0.0.1 instead of localhost in the Ollama address.")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        raise ModelRefused(
            f"The Ollama address must be an IP address on this computer. {_LOOPBACK_HINT}"
        ) from None
    if isinstance(ip, ipaddress.IPv6Address) and (ip.scope_id or ip.ipv4_mapped):
        raise ModelRefused(f"The Ollama address must be 127.0.0.1 or [::1]. {_LOOPBACK_HINT}")
    if not ip.is_loopback:
        raise ModelRefused(
            f"The Ollama address must be on this computer (a loopback address). {_LOOPBACK_HINT}"
        )
    if not port:
        raise ModelRefused(f"The Ollama address must include a port. {_LOOPBACK_HINT}")
    shown = f"[{ip}]" if ip.version == 6 else str(ip)
    return f"http://{shown}:{port}"


class OllamaClient:
    """A connection to Ollama at a checked loopback address.

    ``transport`` is for tests only: it replaces the network with a mock.
    """

    def __init__(self, base_url: str, *, transport: httpx.BaseTransport | None = None) -> None:
        self.base_url = parse_base_url(base_url)
        self._http = httpx.Client(
            base_url=self.base_url,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    def version(self, *, timeout: float = METADATA_TIMEOUT_SECONDS) -> str:
        data = self._request("GET", "/api/version", timeout=timeout)
        version = data.get("version")
        if not isinstance(version, str):
            raise _unreadable()
        return version

    def check_model(self, name: str, *, timeout: float = METADATA_TIMEOUT_SECONDS) -> LocalModel:
        """Check that ``name`` is installed, runs on this computer and supports tools."""
        if not name:
            raise ModelRefused("No model is set. Choose one that supports tool calling.")
        wanted = {name} if ":" in name else {name, f"{name}:latest"}
        listed = self._request("GET", "/api/tags", timeout=timeout).get("models")
        if not isinstance(listed, list):
            raise _unreadable()
        matches = [entry for entry in listed if isinstance(entry, dict) and _names(entry) & wanted]
        if not matches:
            raise ModelRefused(
                f"The model {name} is not installed in Ollama. Install it with: ollama pull {name}"
            )
        if any(_is_remote(entry) for entry in matches):
            raise _cloud(name)
        entry = matches[0]
        listed_name, digest = entry.get("name"), entry.get("digest")
        if not isinstance(listed_name, str) or not isinstance(digest, str) or not digest:
            raise _unreadable()

        shown = self._request("POST", "/api/show", body={"model": listed_name}, timeout=timeout)
        if _is_remote(shown):
            raise _cloud(name)
        capabilities = shown.get("capabilities")
        if not isinstance(capabilities, list) or "tools" not in capabilities:
            raise ModelRefused(
                f"The model {name} does not support tool calling, which FileDora needs. "
                "Choose a model that does."
            )
        return LocalModel(
            name=listed_name,
            digest=digest,
            capabilities=tuple(c for c in capabilities if isinstance(c, str)),
        )

    def _request(
        self, method: str, path: str, *, timeout: float, body: object = None
    ) -> dict[str, Any]:
        """Send one request and return its JSON object reply."""
        try:
            with self._http.stream(method, path, json=body, timeout=timeout) as response:
                if response.status_code != 200:
                    raise ModelError(f"Ollama answered with HTTP status {response.status_code}.")
                content = bytearray()
                for chunk in response.iter_bytes():
                    content += chunk
                    if len(content) > MAX_RESPONSE_BYTES:
                        raise ModelError("Ollama's reply was too large.")
        except httpx.TimeoutException:
            raise ModelTimeout("Ollama did not answer in time.") from None
        except httpx.HTTPError:
            raise ModelError(f"Could not reach Ollama at {self.base_url}. Is it running?") from None
        try:
            data = json.loads(content)
        except (ValueError, RecursionError):
            raise _unreadable() from None
        if not isinstance(data, dict):
            raise _unreadable()
        return data


def _names(entry: dict[str, Any]) -> set[str]:
    return {value for value in (entry.get("name"), entry.get("model")) if isinstance(value, str)}


def _is_remote(data: dict[str, Any]) -> bool:
    return bool(data.get("remote_host") or data.get("remote_model"))


def _cloud(name: str) -> ModelRefused:
    return ModelRefused(
        f"The model {name} runs on a remote server (an Ollama cloud model). "
        "FileDora only uses models that run on this computer."
    )


def _unreadable() -> ModelError:
    return ModelError("Ollama sent a reply FileDora could not read.")
