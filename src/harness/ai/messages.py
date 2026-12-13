"""The messages that make up a conversation.

A model has no memory between requests. The full list of messages is sent every
time, so this list *is* what the model knows about the conversation:

    UserMessage        "What does the README say?"
    AssistantMessage   text + a call to the `read` tool
    ToolResultMessage  the file contents
    AssistantMessage   "It says..."

These types belong to no provider. Each adapter converts them to its own format.
"""

from typing import Annotated, Literal

from pydantic import Field, JsonValue

from harness.ai.base import DataModel


class TextBlock(DataModel):
    """Text written by the model."""

    type: Literal["text"] = "text"
    text: str


class ToolCallBlock(DataModel):
    """A request from the model to run a tool. The model never runs it itself."""

    type: Literal["tool_call"] = "tool_call"
    id: str
    name: str
    arguments: dict[str, JsonValue]


class ReasoningBlock(DataModel):
    """The model's private reasoning, kept only so it can be sent back.

    Providers need it returned along with tool results, or the model loses its train
    of thought. It is often encrypted, so we store it exactly as it came and never
    look inside. Only the provider that wrote it can use it.
    """

    type: Literal["reasoning"] = "reasoning"
    provider: str
    data: dict[str, JsonValue]


type AssistantBlock = Annotated[
    TextBlock | ToolCallBlock | ReasoningBlock, Field(discriminator="type")
]


class UserMessage(DataModel):
    """Something the user said."""

    role: Literal["user"] = "user"
    content: str


class AssistantMessage(DataModel):
    """One complete model response, with its blocks in the order they were written."""

    role: Literal["assistant"] = "assistant"
    content: tuple[AssistantBlock, ...]

    @property
    def text(self) -> str:
        """All text in the response, without tool calls or reasoning."""
        return "".join(b.text for b in self.content if isinstance(b, TextBlock))

    @property
    def tool_calls(self) -> tuple[ToolCallBlock, ...]:
        """The tools the model wants to run. Empty means it has finished."""
        return tuple(b for b in self.content if isinstance(b, ToolCallBlock))


class ToolResultMessage(DataModel):
    """What a tool returned, linked to the request by `tool_call_id`.

    `content` is all the model sees, so errors must be explained there too.
    `is_error` lets our own code spot a failure without reading the text.
    """

    role: Literal["tool_result"] = "tool_result"
    tool_call_id: str
    content: str
    is_error: bool = False


type Message = Annotated[
    UserMessage | AssistantMessage | ToolResultMessage, Field(discriminator="role")
]
