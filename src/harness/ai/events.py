"""What a provider reports while a model is responding.

A response arrives in small pieces. Each adapter turns its provider's stream into
these events, so nothing above this layer sees a provider's own format:

    TextDelta         "Let me "
    TextDelta         "look."
    ToolCallWriting   read
    ResponseFinished  the complete AssistantMessage

Every stream ends with exactly one ResponseFinished or ResponseFailed.
"""

from typing import Annotated, Literal

from pydantic import Field

from harness.ai.base import DataModel
from harness.ai.messages import AssistantMessage


class TextDelta(DataModel):
    """The next piece of text. Only for live display."""

    type: Literal["text_delta"] = "text_delta"
    text: str


class ToolCallWriting(DataModel):
    """The model has begun writing a tool call. Nothing is running yet.

    The arguments are not complete yet, so this cannot be run. It lets a frontend
    show activity while the model writes something long, such as a whole file.
    """

    type: Literal["tool_call_writing"] = "tool_call_writing"
    id: str
    name: str


class Usage(DataModel):
    """Tokens used by one request."""

    input_tokens: int
    """Everything we sent, including the cached part."""
    cached_input_tokens: int = 0
    """The part of `input_tokens` the provider had cached, usually billed for less."""
    output_tokens: int


class ResponseFinished(DataModel):
    """The response ended normally. `message` is what goes into the history."""

    type: Literal["response_finished"] = "response_finished"
    message: AssistantMessage
    stop_reason: Literal["done", "tool_calls", "max_tokens"]
    """`max_tokens` means the response was cut off, so it may be incomplete."""
    usage: Usage | None = None
    """None if the provider did not report it."""


class ResponseFailed(DataModel):
    """The request failed, possibly after some text had already arrived."""

    type: Literal["response_failed"] = "response_failed"
    error: str
    retryable: bool
    """True for temporary problems such as rate limits, False for a bad API key."""


type ProviderEvent = Annotated[
    TextDelta | ToolCallWriting | ResponseFinished | ResponseFailed,
    Field(discriminator="type"),
]
