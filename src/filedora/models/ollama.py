"""The connection to a local Ollama server.

This is the only module that opens network connections. The rules:

- The address must be ``http://`` with a literal loopback IP and a port, such as
  ``http://127.0.0.1:11434``. A host name, even ``localhost``, is refused, because name lookup
  could point it somewhere else. The address is checked before any connection is made.
- Redirects are never followed, and proxy settings from the environment are ignored
  (``trust_env=False``), so a request can only go to that address.
- Replies are read up to :data:`MAX_RESPONSE_BYTES` and must be JSON objects.
- ``timeout`` limits the whole request, not only each read: a reply that keeps trickling in
  stops at the first chunk after the deadline. (httpx's own timeout applies to each read.)
- Lone surrogates, which cannot be encoded as UTF-8, are replaced with U+FFFD in every reply and
  in every request body, so text from the model or a question typed with invalid bytes can
  never crash a request or the output.
- A model is used only if Ollama lists it as installed, nothing marks it as remote (Ollama's
  cloud models carry ``remote_host`` or ``remote_model``), and it reports tool calling.

Error messages never include what the server sent back.

``chat`` sends the whole conversation each time with ``stream: false``, a temperature of 0 and a
fixed context size, and returns the model's reply as received. Judging the reply (one known
tool, valid arguments) is the engine's job, so odd tool calls are passed on, not rejected here.
Any ``thinking`` text in the reply is dropped.
"""

import ipaddress
import json
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Self
from urllib.parse import urlsplit

import httpx

from filedora.models.base import (
    Message,
    ModelError,
    ModelRefused,
    ModelReply,
    ModelTimeout,
    ToolCall,
)
from filedora.types import ToolSpec

MAX_RESPONSE_BYTES = 4 * 1024 * 1024
METADATA_TIMEOUT_SECONDS = 10.0
DEFAULT_CONTEXT_TOKENS = 16384
"""Room for the prompt, the tool schemas and up to six turns of tool results. Ollama's own
default is smaller, and a conversation that overflows it is silently cut. Chosen in milestone 3c."""
_LONE_SURROGATE = re.compile("[\ud800-\udfff]")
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

    ``model`` is the model ``chat`` uses; check it first with :meth:`check_model`.
    ``transport`` and ``monotonic`` are for tests only: they replace the network with a mock
    and the clock used for the total time of a request.
    """

    def __init__(
        self,
        base_url: str,
        *,
        model: str = "",
        context_tokens: int = DEFAULT_CONTEXT_TOKENS,
        transport: httpx.BaseTransport | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.base_url = parse_base_url(base_url)
        self.model = model
        self._monotonic = monotonic
        self._options = {"temperature": 0, "num_ctx": context_tokens}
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

    @property
    def settings(self) -> dict[str, Any]:
        """The model and settings sent with every chat request, for reports."""
        return {"model": self.model, **self._options}

    def chat(
        self, messages: Sequence[Message], tools: Sequence[ToolSpec], *, timeout: float
    ) -> ModelReply:
        """Send the conversation and return the model's next reply."""
        if not self.model:
            raise ModelRefused("No model is set. Choose one that supports tool calling.")
        body = {
            "model": self.model,
            "messages": [_message(message) for message in messages],
            "tools": [_tool(spec) for spec in tools],
            "stream": False,
            "options": self._options,
        }
        message = self._request("POST", "/api/chat", body=body, timeout=timeout).get("message")
        if not isinstance(message, dict):
            raise _unreadable()
        content = message.get("content", "")
        tool_calls = message.get("tool_calls") or []
        if not isinstance(content, str) or not isinstance(tool_calls, list):
            raise _unreadable()
        return ModelReply(content=content, tool_calls=tuple(_tool_call(c) for c in tool_calls))

    def version(self, *, timeout: float = METADATA_TIMEOUT_SECONDS) -> str:
        data = self._request("GET", "/api/version", timeout=timeout)
        version = data.get("version")
        if not isinstance(version, str):
            raise _unreadable()
        return version

    def cloud_disabled(self, *, timeout: float = METADATA_TIMEOUT_SECONDS) -> bool | None:
        """Whether Ollama's cloud features are turned off, or ``None`` if the reply is unclear.

        ``/api/status`` is undocumented (it replies ``{"cloud": {"disabled": ..., ...}}``), so
        this is advice for ``doctor`` only. FileDora's own local-only checks never depend on it.
        """
        cloud = self._request("GET", "/api/status", timeout=timeout).get("cloud")
        disabled = cloud.get("disabled") if isinstance(cloud, dict) else None
        return disabled if isinstance(disabled, bool) else None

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
        """Send one request and return its JSON object reply.

        ``timeout`` limits the whole request: httpx applies it to each read, and the deadline is
        checked again after every chunk of the reply.
        """
        deadline = self._monotonic() + timeout
        sent = _replace_lone_surrogates(body)
        try:
            with self._http.stream(method, path, json=sent, timeout=timeout) as response:
                if response.status_code != 200:
                    raise ModelError(f"Ollama answered with HTTP status {response.status_code}.")
                content = bytearray()
                for chunk in response.iter_bytes():
                    content += chunk
                    if len(content) > MAX_RESPONSE_BYTES:
                        raise ModelError("Ollama's reply was too large.")
                    self._check_deadline(deadline)
        except httpx.TimeoutException:
            raise _timeout() from None
        except httpx.HTTPError:
            raise ModelError(f"Could not reach Ollama at {self.base_url}. Is it running?") from None
        try:
            data = _replace_lone_surrogates(json.loads(content))
        except (ValueError, RecursionError):
            raise _unreadable() from None
        if not isinstance(data, dict):
            raise _unreadable()
        return data

    def _check_deadline(self, deadline: float) -> None:
        if self._monotonic() > deadline:
            raise _timeout()


def _message(message: Message) -> dict[str, Any]:
    sent: dict[str, Any] = {"role": message.role, "content": message.content}
    if message.tool_calls:
        sent["tool_calls"] = [
            {
                "function": {
                    "name": call.name,
                    # Ollama expects an object; anything else was already refused as invalid.
                    "arguments": call.arguments if isinstance(call.arguments, dict) else {},
                }
            }
            for call in message.tool_calls
        ]
    if message.tool_name is not None:
        sent["tool_name"] = message.tool_name
    return sent


def _tool(spec: ToolSpec) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": spec.name,
            "description": spec.description,
            "parameters": spec.parameters,
        },
    }


def _tool_call(raw: object) -> ToolCall:
    """A tool call as received. A missing or non-text name becomes "", an unknown tool."""
    function = raw.get("function") if isinstance(raw, dict) else None
    if not isinstance(function, dict):
        return ToolCall(name="", arguments=None)
    name = function.get("name")
    return ToolCall(name=name if isinstance(name, str) else "", arguments=function.get("arguments"))


def _names(entry: dict[str, Any]) -> set[str]:
    return {value for value in (entry.get("name"), entry.get("model")) if isinstance(value, str)}


def _is_remote(data: dict[str, Any]) -> bool:
    return bool(data.get("remote_host") or data.get("remote_model"))


def _cloud(name: str) -> ModelRefused:
    return ModelRefused(
        f"The model {name} runs on a remote server (an Ollama cloud model). "
        "FileDora only uses models that run on this computer."
    )


def _replace_lone_surrogates(value: Any) -> Any:
    """``value`` with every lone surrogate in its strings, keys included, replaced by U+FFFD.

    JSON can carry them (an escape such as ``\\udcff``), and so can a question typed with
    invalid bytes on Linux. They cannot be encoded as UTF-8.
    """
    if isinstance(value, str):
        return _LONE_SURROGATE.sub("\ufffd", value)
    if isinstance(value, dict):
        return {_replace_lone_surrogates(k): _replace_lone_surrogates(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_replace_lone_surrogates(item) for item in value]
    return value


def _timeout() -> ModelTimeout:
    return ModelTimeout("Ollama did not answer in time.")


def _unreadable() -> ModelError:
    return ModelError("Ollama sent a reply FileDora could not read.")
