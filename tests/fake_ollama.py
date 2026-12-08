"""A fake Ollama server for CLI and service tests. It never touches the network.

It answers ``/api/version``, ``/api/status``, ``/api/tags``, ``/api/show`` and ``/api/chat``
through ``httpx.MockTransport`` and records every request. :meth:`FakeOllama.install` makes the
engine's ``OllamaClient`` use it, so the real client code (address checks, local-only checks,
reply parsing) still runs.

Chat replies are given in order. Each is a message dict (see :func:`call`), an
``httpx.Response`` to send as is, or an exception for the transport to raise.
"""

import functools
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

from filedora.engine import service
from filedora.models.ollama import OllamaClient

DEFAULT_MODEL = "example:8b"

ChatReply = dict[str, Any] | httpx.Response | Exception

CLOUD_OFF: dict[str, Any] = {"cloud": {"disabled": True, "source": "env"}}
CLOUD_ON: dict[str, Any] = {"cloud": {"disabled": False, "source": "none"}}


def call(name: str, **arguments: Any) -> dict[str, Any]:
    """An assistant message with one tool call, as Ollama sends it."""
    return {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}


def installed(
    name: str = DEFAULT_MODEL,
    *,
    capabilities: tuple[str, ...] = ("completion", "tools"),
    remote: bool = False,
) -> dict[str, Any]:
    """An ``/api/tags`` entry, plus the capabilities ``/api/show`` reports for it."""
    entry: dict[str, Any] = {
        "name": name,
        "model": name,
        "digest": hashlib.sha256(name.encode()).hexdigest(),
        "capabilities": list(capabilities),
    }
    if remote:
        entry["remote_host"] = "https://ollama.com:443"
        entry["remote_model"] = name
    return entry


@dataclass
class FakeOllama:
    models: list[dict[str, Any]] = field(default_factory=lambda: [installed()])
    replies: list[ChatReply] = field(default_factory=list)
    unreachable: bool = False
    version: str | Exception = "0.40.21"
    """The ``/api/version`` reply, or an exception for the transport to raise."""
    status: dict[str, Any] | httpx.Response = field(default_factory=lambda: dict(CLOUD_OFF))
    """The ``/api/status`` reply: a JSON body, or an ``httpx.Response`` to send as is."""
    requests: list[httpx.Request] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.replies = list(self.replies)  # replies are used up; never change the caller's list

    @property
    def chat_bodies(self) -> list[dict[str, Any]]:
        bodies = [json.loads(r.content) for r in self.requests if r.url.path == "/api/chat"]
        return [body for body in bodies if isinstance(body, dict)]

    def install(self, monkeypatch: pytest.MonkeyPatch) -> "FakeOllama":
        client = functools.partial(OllamaClient, transport=httpx.MockTransport(self.handler))
        monkeypatch.setattr(service, "OllamaClient", client)
        return self

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.unreachable:
            raise httpx.ConnectError("connection refused", request=request)
        if request.url.path == "/api/version":
            if isinstance(self.version, Exception):
                raise self.version
            return httpx.Response(200, json={"version": self.version})
        if request.url.path == "/api/status":
            if isinstance(self.status, httpx.Response):
                return self.status
            return httpx.Response(200, json=self.status)
        if request.url.path == "/api/tags":
            tags = [{k: v for k, v in m.items() if k != "capabilities"} for m in self.models]
            return httpx.Response(200, json={"models": tags})
        if request.url.path == "/api/show":
            wanted = json.loads(request.content)["model"]
            for model in self.models:
                if model["name"] == wanted:
                    shown = {"capabilities": model["capabilities"]}
                    if "remote_host" in model:
                        shown["remote_host"] = model["remote_host"]
                    return httpx.Response(200, json=shown)
            return httpx.Response(404, json={"error": "model not found"})
        if request.url.path == "/api/chat":
            if not self.replies:
                raise AssertionError("the test scripted no more chat replies")
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            if isinstance(reply, httpx.Response):
                return reply
            model = json.loads(request.content)["model"]
            message = {"role": "assistant", **reply}
            return httpx.Response(200, json={"model": model, "message": message, "done": True})
        return httpx.Response(404)
