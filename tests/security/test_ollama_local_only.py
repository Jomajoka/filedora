"""FileDora only talks to a model server on this computer, and only uses models that run here.
Safety tests: never weaken, skip or delete them.

- The Ollama address must be a literal loopback IP with a port. Anything else is refused before
  any connection is made.
- Redirects are never followed, and proxy settings from the environment are ignored, so a
  request can't be sent somewhere else.
- A model is used only if Ollama lists it as installed, nothing marks it as remote (cloud), and
  it supports tool calling.

The redirect and proxy tests use small HTTP servers on 127.0.0.1, because a mocked transport
would bypass the very settings under test. No real Ollama is contacted.
"""

import json
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx
import pytest

from filedora.models.base import ModelError, ModelRefused
from filedora.models.ollama import OllamaClient, parse_base_url

ACCEPTED = [
    ("http://127.0.0.1:11434", "http://127.0.0.1:11434"),
    ("http://127.0.0.1:11434/", "http://127.0.0.1:11434"),
    ("http://127.8.9.10:8080", "http://127.8.9.10:8080"),
    ("http://[::1]:11434", "http://[::1]:11434"),
    ("HTTP://127.0.0.1:11434", "http://127.0.0.1:11434"),
]

REFUSED = [
    "",
    "127.0.0.1:11434",
    "http://localhost:11434",
    "http://LOCALHOST:11434",
    "https://127.0.0.1:11434",
    "file:///etc/passwd",
    "http://8.8.8.8:11434",
    "http://0.0.0.0:11434",
    "http://192.168.1.5:11434",
    "http://[::]:11434",
    "http://[::ffff:127.0.0.1]:11434",
    "http://[fe80::1%251]:11434",
    "http://[::1%251]:11434",
    "http://example.com:11434",
    "http://127.0.0.1.example.com:11434",
    "http://127.1:11434",
    "http://2130706433:11434",
    "http://0x7f000001:11434",
    "http://user:secret@127.0.0.1:11434",
    "http://127.0.0.1@example.com:11434",
    "http://127.0.0.1",
    "http://127.0.0.1:0",
    "http://127.0.0.1:99999",
    "http://127.0.0.1:11434/api",
    "http://127.0.0.1:11434/?next=http://example.com",
    "http://127.0.0.1:11434/#fragment",
]


@pytest.mark.parametrize(("url", "normalised"), ACCEPTED)
def test_loopback_addresses_are_accepted(url: str, normalised: str) -> None:
    assert parse_base_url(url) == normalised


@pytest.mark.parametrize("url", REFUSED)
def test_other_addresses_are_refused(url: str) -> None:
    with pytest.raises(ModelRefused):
        parse_base_url(url)


@pytest.mark.parametrize("url", REFUSED)
def test_refused_address_makes_no_request(url: str) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"version": "0.0.0"})

    with pytest.raises(ModelRefused):
        OllamaClient(url, transport=httpx.MockTransport(handler))
    assert requests == []


def test_localhost_refusal_says_what_to_use() -> None:
    with pytest.raises(ModelRefused, match=r"127\.0\.0\.1"):
        parse_base_url("http://localhost:11434")


# --- Real loopback servers: redirects and proxies ---------------------------------------------


class Server:
    """An HTTP server on 127.0.0.1 that records every request it receives."""

    def __init__(self, respond: Callable[[BaseHTTPRequestHandler], None]) -> None:
        self.received: list[str] = []
        server_self = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                server_self.received.append(self.path)
                respond(self)

            do_POST = do_GET

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def send_json(handler: BaseHTTPRequestHandler, data: object, status: int = 200) -> None:
    body = json.dumps(data).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


@pytest.fixture
def servers() -> Iterator[list[Server]]:
    started: list[Server] = []
    yield started
    for server in started:
        server.close()


def test_redirects_are_never_followed(servers: list[Server]) -> None:
    elsewhere = Server(lambda h: send_json(h, {"version": "9.9.9"}))
    servers.append(elsewhere)

    def redirect(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(302)
        handler.send_header("Location", f"{elsewhere.url}/api/version")
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    ollama = Server(redirect)
    servers.append(ollama)

    with OllamaClient(ollama.url) as client, pytest.raises(ModelError):
        client.version()
    assert ollama.received == ["/api/version"]
    assert elsewhere.received == []


@pytest.mark.parametrize("variable", ["HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"])
def test_proxy_settings_are_ignored(
    servers: list[Server], monkeypatch: pytest.MonkeyPatch, variable: str
) -> None:
    proxy = Server(lambda h: send_json(h, {"version": "proxied"}))
    ollama = Server(lambda h: send_json(h, {"version": "0.40.21"}))
    servers.extend([proxy, ollama])
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(variable, proxy.url)

    with OllamaClient(ollama.url) as client:
        assert client.version() == "0.40.21"
    assert proxy.received == []
    assert ollama.received == ["/api/version"]


# --- Which models may be used -----------------------------------------------------------------


def fake_ollama(tags: list[dict[str, Any]], show: dict[str, Any]) -> tuple[OllamaClient, list[str]]:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": tags})
        if request.url.path == "/api/show":
            return httpx.Response(200, json=show)
        return httpx.Response(404)

    client = OllamaClient("http://127.0.0.1:11434", transport=httpx.MockTransport(handler))
    return client, paths


def local_entry(name: str = "example-model:8b", **extra: Any) -> dict[str, Any]:
    return {"name": name, "model": name, "digest": "ab" * 32, "size": 5_000_000_000, **extra}


TOOLS = {"capabilities": ["completion", "tools"]}


@pytest.mark.parametrize(
    "remote",
    [
        {"remote_host": "https://ollama.com:443", "remote_model": "example-model:8b"},
        {"remote_host": "https://ollama.com:443"},
        {"remote_model": "example-model:8b"},
    ],
)
def test_cloud_models_are_refused(remote: dict[str, str]) -> None:
    client, _ = fake_ollama([local_entry(**remote)], TOOLS)
    with pytest.raises(ModelRefused, match="cloud"):
        client.check_model("example-model:8b")


def test_model_marked_remote_by_show_is_refused() -> None:
    show = {**TOOLS, "remote_host": "https://ollama.com:443"}
    client, _ = fake_ollama([local_entry()], show)
    with pytest.raises(ModelRefused, match="cloud"):
        client.check_model("example-model:8b")


def test_model_that_is_not_installed_is_refused() -> None:
    client, paths = fake_ollama([local_entry("other-model:8b")], TOOLS)
    with pytest.raises(ModelRefused, match="not installed"):
        client.check_model("example-model:8b")
    assert "/api/show" not in paths


@pytest.mark.parametrize(
    "show",
    [
        {"capabilities": ["completion"]},
        {"capabilities": []},
        {"capabilities": "tools"},
        {},
    ],
)
def test_model_without_tool_support_is_refused(show: dict[str, Any]) -> None:
    client, _ = fake_ollama([local_entry()], show)
    with pytest.raises(ModelRefused, match="tool"):
        client.check_model("example-model:8b")


def test_local_model_with_tools_is_accepted() -> None:
    client, paths = fake_ollama([local_entry()], TOOLS)
    model = client.check_model("example-model:8b")
    assert model.name == "example-model:8b"
    assert model.digest == "ab" * 32
    assert paths == ["/api/tags", "/api/show"]
