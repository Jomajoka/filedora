"""A scripted model for tests and examples. It never touches the network.

Give it the replies to return, in order. Each one is a :class:`ModelReply`, an exception to
raise (such as :class:`ModelTimeout`), or a function that builds a reply from the messages so
far. Every request is recorded in ``calls``, so tests can check what the model was sent.
"""

from collections import deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from filedora.models.base import Message, ModelReply, ToolCall
from filedora.types import ToolSpec

Reply = ModelReply | BaseException | Callable[[tuple[Message, ...]], ModelReply]


class FakeModelExhausted(AssertionError):
    """The test asked for more replies than it scripted. Deliberately not a ModelError."""


@dataclass(frozen=True)
class FakeCall:
    messages: tuple[Message, ...]
    tools: tuple[ToolSpec, ...]
    timeout: float


class FakeModelClient:
    def __init__(self, replies: Iterable[Reply]) -> None:
        self._replies: deque[Reply] = deque(replies)
        self.calls: list[FakeCall] = []

    @property
    def remaining(self) -> int:
        return len(self._replies)

    def chat(
        self, messages: Sequence[Message], tools: Sequence[ToolSpec], *, timeout: float
    ) -> ModelReply:
        sent = tuple(messages)
        self.calls.append(FakeCall(messages=sent, tools=tuple(tools), timeout=timeout))
        if not self._replies:
            raise FakeModelExhausted(f"no scripted reply left for request {len(self.calls)}")
        reply = self._replies.popleft()
        if isinstance(reply, BaseException):
            raise reply
        if isinstance(reply, ModelReply):
            return reply
        return reply(sent)


def tool_call_reply(name: str, arguments: Any) -> ModelReply:
    """A reply with one tool call."""
    return ModelReply(tool_calls=(ToolCall(name=name, arguments=arguments),))
