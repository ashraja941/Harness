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


class _AssistantBlockBase(DataModel):
    provider_data: dict[str, JsonValue] | None = None
    """Extra data the provider wants back with this block, such as a signature or
    encrypted reasoning. Stored exactly as it came, and only read by the adapter for
    the provider that sent it."""


class TextBlock(_AssistantBlockBase):
    type: Literal["text"] = "text"
    text: str


class ToolCallBlock(_AssistantBlockBase):
    """A request from the model to run a tool. The model never runs it itself."""

    type: Literal["tool_call"] = "tool_call"
    id: str
    name: str
    arguments: dict[str, JsonValue]


class ReasoningBlock(_AssistantBlockBase):
    """The model's thinking before it answered or called a tool.

    Providers need it returned along with tool results, or the model loses its train
    of thought. What they need is in `provider_data`; `text` is only for people.
    """

    type: Literal["reasoning"] = "reasoning"
    text: str
    """The readable part, often a summary. Empty if the provider hides it."""


type AssistantBlock = Annotated[
    TextBlock | ToolCallBlock | ReasoningBlock, Field(discriminator="type")
]


class UserMessage(DataModel):
    role: Literal["user"] = "user"
    content: str
    source: Literal["user", "harness"] = "user"
    """Who wrote it. The model is not told, so a note from the harness must make that
    clear in its text."""


class AssistantMessage(DataModel):
    """One model response, with its blocks in the order they were written.

    It can be incomplete: cut off at the token limit, or only the text the user saw
    before they cancelled.
    """

    role: Literal["assistant"] = "assistant"
    provider: str
    """Which adapter wrote this, such as "openai". Others must ignore its
    `provider_data`."""
    model: str
    """Which model wrote this. Some reasoning only works within one model family."""
    content: tuple[AssistantBlock, ...]

    @property
    def text(self) -> str:
        """All text in the response, without tool calls or reasoning."""
        return "".join(b.text for b in self.content if isinstance(b, TextBlock))

    @property
    def tool_calls(self) -> tuple[ToolCallBlock, ...]:
        """The tools the model wants to run. Empty means it has finished, unless the
        message is incomplete."""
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
