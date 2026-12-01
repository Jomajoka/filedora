"""The model interface and the scripted fake model that the agent tests run against."""

from collections.abc import Sequence

import pytest
from pydantic import ValidationError

from filedora.models.base import (
    Message,
    ModelClient,
    ModelError,
    ModelReply,
    ModelTimeout,
    ToolCall,
)
from filedora.models.fake import FakeModelClient, FakeModelExhausted, tool_call_reply
from filedora.tools.schemas import TOOL_SPECS

QUESTION = (Message(role="user", content="find my budget notes"),)


def test_replies_are_returned_in_order() -> None:
    first = tool_call_reply("search_text", {"terms": ["budget"]})
    second = tool_call_reply("finish", {"file_ids": []})
    fake = FakeModelClient([first, second])

    assert fake.chat(QUESTION, TOOL_SPECS, timeout=120) == first
    assert fake.chat(QUESTION, TOOL_SPECS, timeout=120) == second
    assert fake.remaining == 0


def test_every_request_is_recorded() -> None:
    fake = FakeModelClient([ModelReply(content="hello")])
    messages = [*QUESTION]

    fake.chat(messages, TOOL_SPECS, timeout=42.5)
    messages.append(Message(role="user", content="added after the request"))

    (call,) = fake.calls
    assert call.messages == QUESTION
    assert call.tools == TOOL_SPECS
    assert call.timeout == 42.5


def test_scripted_exceptions_are_raised() -> None:
    fake = FakeModelClient([ModelTimeout("too slow"), ModelError("server error")])

    with pytest.raises(ModelTimeout):
        fake.chat(QUESTION, TOOL_SPECS, timeout=1)
    with pytest.raises(ModelError):
        fake.chat(QUESTION, TOOL_SPECS, timeout=1)
    assert len(fake.calls) == 2


def test_a_reply_can_depend_on_the_messages() -> None:
    def echo_count(messages: Sequence[Message]) -> ModelReply:
        return ModelReply(content=str(len(messages)))

    fake = FakeModelClient([echo_count])

    assert fake.chat(QUESTION, TOOL_SPECS, timeout=1).content == "1"


def test_running_out_of_replies_is_a_test_error_not_a_model_error() -> None:
    fake = FakeModelClient([])

    with pytest.raises(FakeModelExhausted) as info:
        fake.chat(QUESTION, TOOL_SPECS, timeout=1)
    assert not isinstance(info.value, ModelError)


def test_fake_model_is_a_model_client() -> None:
    client: ModelClient = FakeModelClient([])
    assert isinstance(client, FakeModelClient)


def test_timeout_is_a_model_error() -> None:
    assert issubclass(ModelTimeout, ModelError)


def test_tool_call_arguments_are_kept_exactly_as_sent() -> None:
    raw = '{"terms": ["budget"'
    reply = ModelReply(tool_calls=(ToolCall(name="search_text", arguments=raw),))

    assert reply.tool_calls[0].arguments == raw


@pytest.mark.parametrize(
    "fields",
    [
        {"role": "moderator", "content": "x"},
        {"role": "user", "content": "x", "tool_name": "search_text"},
        {"role": "tool", "content": "{}"},
        {"role": "user", "tool_calls": (ToolCall(name="finish", arguments={}),)},
        {"role": "user", "content": "x", "extra": 1},
    ],
)
def test_malformed_messages_are_refused(fields: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Message.model_validate(fields)


def test_valid_tool_and_assistant_messages() -> None:
    call = ToolCall(name="finish", arguments={"file_ids": []})
    assistant = Message(role="assistant", tool_calls=(call,))
    result = Message(role="tool", tool_name="finish", content="{}")

    assert assistant.tool_calls == (call,)
    assert result.tool_name == "finish"
