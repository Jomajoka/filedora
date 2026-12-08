"""OllamaClient.chat: how the conversation is sent to Ollama and how replies come back."""

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from filedora.models.base import Message, ModelError, ModelRefused, ModelTimeout, ToolCall
from filedora.models.ollama import DEFAULT_CONTEXT_TOKENS, OllamaClient
from filedora.tools.schemas import TOOL_SPECS

MARKER = "MARKER-31f0a9c6-must-not-be-echoed"

CONVERSATION = (
    Message(role="system", content="You find files."),
    Message(role="user", content="where is my dal recipe?"),
    Message(
        role="assistant",
        content="",
        tool_calls=(ToolCall(name="search_text", arguments={"terms": ["lentils"]}),),
    ),
    Message(role="tool", tool_name="search_text", content='{"hits": []}'),
)


def reply(message: dict[str, Any]) -> dict[str, Any]:
    return {"model": "example:8b", "message": {"role": "assistant", **message}, "done": True}


def ollama(handler: Callable[[httpx.Request], httpx.Response], **kwargs: Any) -> OllamaClient:
    return OllamaClient(
        "http://127.0.0.1:11434",
        model="example:8b",
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def recording(response: httpx.Response) -> tuple[OllamaClient, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return response

    return ollama(handler), requests


def sent(request: httpx.Request) -> dict[str, Any]:
    body = json.loads(request.content)
    assert isinstance(body, dict)
    return body


# --- The request ------------------------------------------------------------------------------


def test_request_goes_to_the_chat_endpoint_without_streaming() -> None:
    client, requests = recording(httpx.Response(200, json=reply({"content": "hi"})))
    client.chat(CONVERSATION, TOOL_SPECS, timeout=30)

    (request,) = requests
    assert request.method == "POST"
    assert request.url.path == "/api/chat"
    body = sent(request)
    assert body["model"] == "example:8b"
    assert body["stream"] is False


def test_settings_are_fixed_and_recorded() -> None:
    client, requests = recording(httpx.Response(200, json=reply({"content": "hi"})))
    client.chat(CONVERSATION, TOOL_SPECS, timeout=30)

    options = sent(requests[0])["options"]
    assert options == {"temperature": 0, "num_ctx": DEFAULT_CONTEXT_TOKENS}
    assert client.settings == {
        "model": "example:8b",
        "temperature": 0,
        "num_ctx": DEFAULT_CONTEXT_TOKENS,
    }


def test_context_size_can_be_set() -> None:
    client = ollama(lambda r: httpx.Response(200, json=reply({})), context_tokens=4096)
    assert client.settings["num_ctx"] == 4096


def test_messages_use_ollamas_format() -> None:
    client, requests = recording(httpx.Response(200, json=reply({"content": "hi"})))
    client.chat(CONVERSATION, TOOL_SPECS, timeout=30)

    assert sent(requests[0])["messages"] == [
        {"role": "system", "content": "You find files."},
        {"role": "user", "content": "where is my dal recipe?"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"function": {"name": "search_text", "arguments": {"terms": ["lentils"]}}}
            ],
        },
        {"role": "tool", "content": '{"hits": []}', "tool_name": "search_text"},
    ]


@pytest.mark.parametrize("arguments", ['{"terms": ["x"]', None, ["a", "list"], "text"])
def test_arguments_that_are_not_an_object_are_sent_back_as_empty(arguments: object) -> None:
    conversation = (
        Message(role="user", content="q"),
        Message(role="assistant", tool_calls=(ToolCall(name="search_text", arguments=arguments),)),
    )
    client, requests = recording(httpx.Response(200, json=reply({"content": "hi"})))
    client.chat(conversation, TOOL_SPECS, timeout=30)

    call = sent(requests[0])["messages"][1]["tool_calls"][0]
    assert call == {"function": {"name": "search_text", "arguments": {}}}


def test_tools_use_ollamas_format() -> None:
    client, requests = recording(httpx.Response(200, json=reply({"content": "hi"})))
    client.chat(CONVERSATION, TOOL_SPECS, timeout=30)

    tools = sent(requests[0])["tools"]
    assert [tool["type"] for tool in tools] == ["function"] * len(TOOL_SPECS)
    assert [tool["function"] for tool in tools] == [
        {"name": spec.name, "description": spec.description, "parameters": spec.parameters}
        for spec in TOOL_SPECS
    ]


def test_timeout_is_passed_to_the_request() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.extensions["timeout"])
        return httpx.Response(200, json=reply({"content": "hi"}))

    ollama(handler).chat(CONVERSATION, TOOL_SPECS, timeout=42.5)
    assert set(seen[0].values()) == {42.5}


def test_no_model_is_refused_without_a_request() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=reply({}))

    client = OllamaClient("http://127.0.0.1:11434", transport=httpx.MockTransport(handler))
    with pytest.raises(ModelRefused):
        client.chat(CONVERSATION, TOOL_SPECS, timeout=30)
    assert requests == []


LONE = chr(0xDCFF)
REPLACEMENT = chr(0xFFFD)


def test_lone_surrogates_are_never_sent() -> None:
    # On Linux, a question typed with invalid bytes reaches Python with lone surrogates, which
    # cannot be encoded as UTF-8. They are sent as U+FFFD instead of stopping the request.
    client, requests = recording(httpx.Response(200, json=reply({"content": "ok"})))
    conversation = (*CONVERSATION, Message(role="user", content="where is " + LONE))
    client.chat(conversation, TOOL_SPECS, timeout=30)
    requests[0].content.decode("utf-8")
    assert sent(requests[0])["messages"][-1]["content"] == "where is " + REPLACEMENT


# --- The reply --------------------------------------------------------------------------------


def chat_reply(message: dict[str, Any]) -> Any:
    client, _ = recording(httpx.Response(200, json=reply(message)))
    return client.chat(CONVERSATION, TOOL_SPECS, timeout=30)


def test_lone_surrogates_in_a_chat_reply_are_replaced() -> None:
    message = {
        "content": "thinking " + LONE,
        "tool_calls": [
            {"function": {"name": "search_text", "arguments": {"terms": ["x" + LONE], LONE: 1}}}
        ],
    }
    # json.dumps escapes the lone surrogates, as a server could.
    body = json.dumps(reply(message)).encode("ascii")
    client, _ = recording(httpx.Response(200, content=body))
    result = client.chat(CONVERSATION, TOOL_SPECS, timeout=30)
    assert result.content == "thinking " + REPLACEMENT
    assert result.tool_calls == (
        ToolCall(name="search_text", arguments={"terms": ["x" + REPLACEMENT], REPLACEMENT: 1}),
    )


def test_tool_call_reply() -> None:
    result = chat_reply(
        {
            "content": "",
            "tool_calls": [
                {"function": {"index": 0, "name": "read_file", "arguments": {"file_id": "f1"}}}
            ],
        }
    )
    assert result.content == ""
    assert result.tool_calls == (ToolCall(name="read_file", arguments={"file_id": "f1"}),)


def test_text_reply() -> None:
    result = chat_reply({"content": "I think it's in Recipes."})
    assert result.content == "I think it's in Recipes."
    assert result.tool_calls == ()


def test_several_tool_calls_are_all_kept_for_the_engine_to_judge() -> None:
    calls = [
        {"function": {"name": "search_text", "arguments": {"terms": ["a"]}}},
        {"function": {"name": "finish", "arguments": {"file_ids": []}}},
    ]
    assert len(chat_reply({"tool_calls": calls}).tool_calls) == 2


def test_thinking_is_dropped() -> None:
    result = chat_reply({"content": "", "thinking": f"secret plan {MARKER}"})
    assert MARKER not in result.model_dump_json()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            {"function": {"name": "finish", "arguments": '{"file_ids": []}'}},
            ToolCall(name="finish", arguments='{"file_ids": []}'),
        ),
        ({"function": {"name": "finish"}}, ToolCall(name="finish", arguments=None)),
        ({"function": {"arguments": {"a": 1}}}, ToolCall(name="", arguments={"a": 1})),
        ({"function": {"name": 7, "arguments": {}}}, ToolCall(name="", arguments={})),
        ({"function": "finish"}, ToolCall(name="", arguments=None)),
        ({"name": "finish"}, ToolCall(name="", arguments=None)),
        ("finish", ToolCall(name="", arguments=None)),
    ],
)
def test_odd_tool_calls_reach_the_engine_as_received(raw: object, expected: ToolCall) -> None:
    # Bad tool use is the engine's to judge (and repair), not a connection error.
    assert chat_reply({"tool_calls": [raw]}).tool_calls == (expected,)


@pytest.mark.parametrize("tool_calls", [None, []])
def test_missing_tool_calls_mean_none(tool_calls: object) -> None:
    assert chat_reply({"content": "x", "tool_calls": tool_calls}).tool_calls == ()


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"message": None},
        {"message": "hello"},
        {"message": {"role": "assistant", "content": 5}},
        {"message": {"role": "assistant", "tool_calls": "search_text"}},
    ],
)
def test_unreadable_replies_are_model_errors(body: dict[str, Any]) -> None:
    client, _ = recording(httpx.Response(200, json=body))
    with pytest.raises(ModelError) as caught:
        client.chat(CONVERSATION, TOOL_SPECS, timeout=30)
    assert not isinstance(caught.value, ModelRefused)


def test_error_status_is_a_model_error_without_the_servers_text() -> None:
    client, _ = recording(httpx.Response(500, json={"error": f"model failed {MARKER}"}))
    with pytest.raises(ModelError) as caught:
        client.chat(CONVERSATION, TOOL_SPECS, timeout=30)
    assert "500" in str(caught.value)
    assert MARKER not in str(caught.value)


def test_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    with pytest.raises(ModelTimeout):
        ollama(handler).chat(CONVERSATION, TOOL_SPECS, timeout=1)
