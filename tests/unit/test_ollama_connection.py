"""The Ollama connection: replies, errors, timeouts and size limits, with mocked HTTP."""

import json
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest

from filedora.models.base import ModelError, ModelRefused, ModelTimeout
from filedora.models.ollama import MAX_RESPONSE_BYTES, OllamaClient

MARKER = "MARKER-0b7c41d2-must-not-be-echoed"


def client_for(handler: Callable[[httpx.Request], httpx.Response]) -> OllamaClient:
    return OllamaClient("http://127.0.0.1:11434", transport=httpx.MockTransport(handler))


def replying(response: httpx.Response) -> OllamaClient:
    return client_for(lambda request: response)


def raising(error: Exception) -> OllamaClient:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error

    return client_for(handler)


def test_version() -> None:
    assert replying(httpx.Response(200, json={"version": "0.40.21"})).version() == "0.40.21"


def test_client_closes() -> None:
    with replying(httpx.Response(200, json={"version": "1"})) as client:
        assert client.version() == "1"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, content=b"\xff\xfe"),
        httpx.Response(200, json=["a list"]),
        httpx.Response(200, json={"no_version": True}),
        httpx.Response(200, json={"version": 3}),
        httpx.Response(200, content=b"[" * 100_000 + b"]" * 100_000),
    ],
)
def test_unreadable_replies_are_model_errors(response: httpx.Response) -> None:
    with pytest.raises(ModelError) as caught:
        replying(response).version()
    assert not isinstance(caught.value, ModelRefused)


@pytest.mark.parametrize("status", [301, 404, 500, 503])
def test_error_statuses_are_model_errors(status: int) -> None:
    response = httpx.Response(status, text=f"server said {MARKER}")
    with pytest.raises(ModelError) as caught:
        replying(response).version()
    assert str(status) in str(caught.value)
    assert MARKER not in str(caught.value)


def test_oversized_reply_is_refused() -> None:
    body = json.dumps({"version": "x" * MAX_RESPONSE_BYTES}).encode()
    with pytest.raises(ModelError, match="too large"):
        replying(httpx.Response(200, content=body)).version()


def test_reply_just_under_the_limit_is_read() -> None:
    padding = MAX_RESPONSE_BYTES - len(json.dumps({"version": ""}))
    body = json.dumps({"version": "x" * padding}).encode()
    assert len(body) == MAX_RESPONSE_BYTES
    assert len(replying(httpx.Response(200, content=body)).version()) == padding


@pytest.mark.parametrize(
    "error", [httpx.ReadTimeout("slow"), httpx.ConnectTimeout("slow"), httpx.PoolTimeout("slow")]
)
def test_timeouts(error: Exception) -> None:
    with pytest.raises(ModelTimeout):
        raising(error).version()


@pytest.mark.parametrize(
    "error",
    [httpx.ConnectError("refused"), httpx.ReadError("reset"), httpx.RemoteProtocolError("x")],
)
def test_connection_failures_are_model_errors(error: Exception) -> None:
    with pytest.raises(ModelError, match="Could not reach Ollama") as caught:
        raising(error).version()
    assert not isinstance(caught.value, ModelTimeout)


def test_timeout_is_passed_to_the_request() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.extensions["timeout"])
        return httpx.Response(200, json={"version": "1"})

    client_for(handler).version(timeout=2.5)
    assert set(seen[0].values()) == {2.5}


# --- Total time of a request --------------------------------------------------------------------


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class SlowStream(httpx.SyncByteStream):
    """A reply body whose chunks each take ``step`` seconds on ``clock`` to arrive."""

    def __init__(self, chunks: list[bytes], clock: FakeClock, step: float) -> None:
        self.chunks, self.clock, self.step = chunks, clock, step

    def __iter__(self) -> Iterator[bytes]:
        for chunk in self.chunks:
            self.clock.now += self.step
            yield chunk


def slow_client(
    clock: FakeClock, chunks: list[bytes], *, step: float, header_delay: float = 0.0
) -> OllamaClient:
    def handler(request: httpx.Request) -> httpx.Response:
        clock.now += header_delay
        return httpx.Response(200, stream=SlowStream(chunks, clock, step))

    return OllamaClient(
        "http://127.0.0.1:11434", transport=httpx.MockTransport(handler), monotonic=clock
    )


VERSION_CHUNKS = [b'{"version":', b' "1"', b" ", b" ", b"}"]


def test_a_reply_that_trickles_in_past_the_timeout_times_out() -> None:
    # Each chunk arrives well within the timeout, but together they take 5 s against 2.5 s.
    clock = FakeClock()
    with pytest.raises(ModelTimeout):
        slow_client(clock, VERSION_CHUNKS, step=1.0).version(timeout=2.5)
    assert clock.now <= 100.0 + 2.5 + 1.0  # stopped at the first chunk after the deadline


def test_a_slow_reply_within_the_timeout_is_read() -> None:
    assert slow_client(FakeClock(), VERSION_CHUNKS, step=0.4).version(timeout=2.5) == "1"


def test_headers_that_arrive_after_the_timeout_time_out() -> None:
    client = slow_client(FakeClock(), VERSION_CHUNKS, step=0.0, header_delay=3.0)
    with pytest.raises(ModelTimeout):
        client.version(timeout=2.5)


# --- Lone surrogates in replies ---------------------------------------------------------------

LONE = chr(0xDCFF)
REPLACEMENT = chr(0xFFFD)


@pytest.mark.parametrize(
    "encoded",
    [
        json.dumps(LONE)[1:-1].encode("ascii"),  # the JSON escape for U+DCFF
        LONE.encode("utf-8", "surrogatepass"),  # raw surrogate bytes, which json.loads accepts
    ],
)
def test_lone_surrogates_in_replies_are_replaced(encoded: bytes) -> None:
    body = b'{"version": "0.1' + encoded + b'"}'
    version = replying(httpx.Response(200, content=body)).version()
    assert version == "0.1" + REPLACEMENT
    version.encode("utf-8")


def test_surrogate_pairs_in_replies_are_kept() -> None:
    emoji = chr(0x1F600)
    body = json.dumps({"version": emoji}).encode("ascii")  # sent as an escaped surrogate pair
    assert replying(httpx.Response(200, content=body)).version() == emoji


# --- check_model ------------------------------------------------------------------------------


def ollama_with(tags: object, show: object = None) -> tuple[OllamaClient, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/api/tags":
            return httpx.Response(200, json=tags)
        return httpx.Response(200, json=show)

    return client_for(handler), requests


def entry(name: str, **extra: Any) -> dict[str, Any]:
    return {"name": name, "model": name, "digest": "cd" * 32, **extra}


TOOLS = {"capabilities": ["completion", "tools", "thinking"]}


def test_check_model_asks_show_about_the_listed_name() -> None:
    client, requests = ollama_with({"models": [entry("example:8b")]}, TOOLS)
    model = client.check_model("example:8b")
    assert model.capabilities == ("completion", "tools", "thinking")
    show = requests[1]
    assert show.method == "POST"
    assert json.loads(show.content) == {"model": "example:8b"}


def test_a_name_without_a_tag_means_latest() -> None:
    client, _ = ollama_with({"models": [entry("example:latest")]}, TOOLS)
    assert client.check_model("example").name == "example:latest"


def test_a_tag_is_not_guessed_when_one_is_given() -> None:
    client, _ = ollama_with({"models": [entry("example:latest")]}, TOOLS)
    with pytest.raises(ModelRefused, match="not installed"):
        client.check_model("example:8b")


def test_install_hint_names_the_model() -> None:
    client, _ = ollama_with({"models": []}, TOOLS)
    with pytest.raises(ModelRefused, match="ollama pull example:8b"):
        client.check_model("example:8b")


def test_empty_model_name_is_refused_without_a_request() -> None:
    client, requests = ollama_with({"models": [entry("example:8b")]}, TOOLS)
    with pytest.raises(ModelRefused, match="No model"):
        client.check_model("")
    assert requests == []


@pytest.mark.parametrize(
    "tags",
    [
        {},
        {"models": None},
        {"models": "example:8b"},
        {"models": [{"name": "example:8b"}]},
        {"models": [{"name": "example:8b", "digest": 5}]},
        {"models": [{"name": "example:8b", "digest": ""}]},
        [],
    ],
)
def test_unreadable_model_lists_are_model_errors(tags: object) -> None:
    client, _ = ollama_with(tags, TOOLS)
    with pytest.raises(ModelError) as caught:
        client.check_model("example:8b")
    assert not isinstance(caught.value, ModelRefused)


def test_unrelated_malformed_entries_do_not_block_a_valid_model() -> None:
    client, _ = ollama_with({"models": [{"weird": True}, entry("example:8b")]}, TOOLS)
    assert client.check_model("example:8b").name == "example:8b"


def test_remote_fields_set_to_null_or_empty_mean_local() -> None:
    listed = entry("example:8b", remote_host=None, remote_model="")
    client, _ = ollama_with({"models": [listed]}, TOOLS)
    assert client.check_model("example:8b").name == "example:8b"


@pytest.mark.parametrize("show", [None, [], "tools"])
def test_unreadable_show_replies_are_model_errors(show: object) -> None:
    client, _ = ollama_with({"models": [entry("example:8b")]}, show)
    with pytest.raises(ModelError) as caught:
        client.check_model("example:8b")
    assert not isinstance(caught.value, ModelRefused)


# --- cloud_disabled ---------------------------------------------------------------------------
# Ollama's /api/status is undocumented. Its reply, from api/types.go:
# {"cloud": {"disabled": bool, "source": str}}. Anything else means "unknown" (None).


def test_cloud_disabled_reads_the_status_endpoint() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"cloud": {"disabled": True, "source": "env"}})

    assert client_for(handler).cloud_disabled() is True
    assert [(r.method, r.url.path) for r in requests] == [("GET", "/api/status")]
    assert requests[0].content == b""


def test_cloud_enabled() -> None:
    reply = {"cloud": {"disabled": False, "source": "none"}}
    assert replying(httpx.Response(200, json=reply)).cloud_disabled() is False


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"cloud": None},
        {"cloud": "off"},
        {"cloud": {}},
        {"cloud": {"disabled": "true"}},
        {"cloud": {"disabled": 1}},
        {"cloud": {"disabled": None}},
    ],
)
def test_unexpected_status_replies_mean_unknown(body: dict[str, Any]) -> None:
    assert replying(httpx.Response(200, json=body)).cloud_disabled() is None


def test_status_errors_are_model_errors_without_the_servers_text() -> None:
    response = httpx.Response(404, text=f"404 page not found {MARKER}")
    with pytest.raises(ModelError) as caught:
        replying(response).cloud_disabled()
    assert MARKER not in str(caught.value)


def test_status_unreadable_reply_is_a_model_error() -> None:
    with pytest.raises(ModelError):
        replying(httpx.Response(200, content=b"not json")).cloud_disabled()
