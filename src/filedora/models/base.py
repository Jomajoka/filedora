"""The interface between the agent loop and a model.

The agent loop depends only on this module, never on a particular model server. Nothing here
touches the network. Everything a model sends back is untrusted: tool names and arguments are
kept exactly as received and checked by the engine.
"""

from collections.abc import Sequence
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, model_validator

from filedora.types import ToolSpec

Role = Literal["system", "user", "assistant", "tool"]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ToolCall(_Record):
    """A tool call as the model sent it. Not yet checked."""

    name: str
    arguments: Any
    """Usually an object, but may be text (for example broken JSON) or anything else."""


class Message(_Record):
    role: Role
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    """Only on assistant messages."""
    tool_name: str | None = None
    """Only on tool messages, and required there: which tool produced ``content``."""

    @model_validator(mode="after")
    def _fields_match_role(self) -> "Message":
        if self.tool_calls and self.role != "assistant":
            raise ValueError("only assistant messages have tool calls")
        if (self.role == "tool") != (self.tool_name is not None):
            raise ValueError("tool messages, and only they, name their tool")
        return self


class ModelReply(_Record):
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()


class ModelError(Exception):
    """The model could not be reached or did not answer usably.

    Not raised for invalid tool use, which the engine handles. Messages must not include
    anything from the conversation.
    """


class ModelTimeout(ModelError):
    """The model did not answer within the time allowed."""


class ModelRefused(ModelError):
    """FileDora will not use this model server or model.

    For example: an address that isn't on this computer, a cloud model, a model that isn't
    installed, or one without tool calling. The message says what to change.
    """


class ModelClient(Protocol):
    def chat(
        self, messages: Sequence[Message], tools: Sequence[ToolSpec], *, timeout: float
    ) -> ModelReply:
        """Send the conversation and return the model's next reply.

        Raises :class:`ModelTimeout` after ``timeout`` seconds, or :class:`ModelError`.
        """
        ...
