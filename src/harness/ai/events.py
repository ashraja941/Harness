"""What a provider reports while a model is responding.

A response arrives in small pieces. Each adapter turns its provider's stream into
these events, so nothing above this layer sees a provider's own format:

    ReasoningStarted
      ReasoningDelta           "I should read it."
    ReasoningFinished
    TextStarted
      TextDelta                "Let me "
      TextDelta                "look."
    TextFinished
    ToolCallWritingStarted     read
      ToolCallWritingDelta     {"path": "READ
      ToolCallWritingDelta     ME.md"}
    ToolCallWritingFinished
    ResponseFinished           the complete AssistantMessage

Every stream ends with exactly one ResponseFinished or ResponseFailed. Anything that
started is finished before that, even if the response fails halfway through.

The pieces are only for live display. ResponseFinished has everything in full.
"""

from typing import Annotated, Literal

from pydantic import Field

from harness.ai.base import DataModel
from harness.ai.messages import AssistantMessage


class ReasoningStarted(DataModel):
    """The model has begun thinking. Only one block of reasoning is open at a time."""

    type: Literal["reasoning_started"] = "reasoning_started"


class ReasoningDelta(DataModel):
    """The next piece of readable reasoning.

    There may be none at all, because some providers hide the model's reasoning.
    """

    type: Literal["reasoning_delta"] = "reasoning_delta"
    text: str


class ReasoningFinished(DataModel):
    """The model has stopped thinking, for now. It may think again later."""

    type: Literal["reasoning_finished"] = "reasoning_finished"


class TextStarted(DataModel):
    """The model has begun writing a block of text. Only one is open at a time."""

    type: Literal["text_started"] = "text_started"


class TextDelta(DataModel):
    """The next piece of the open block of text."""

    type: Literal["text_delta"] = "text_delta"
    text: str


class TextFinished(DataModel):
    """The model has stopped writing this block of text."""

    type: Literal["text_finished"] = "text_finished"


class ToolCallWritingStarted(DataModel):
    """The model has begun writing a tool call. Nothing is running yet.

    The arguments are not complete yet, so this cannot be run.
    """

    type: Literal["tool_call_writing_started"] = "tool_call_writing_started"
    id: str
    name: str


class ToolCallWritingDelta(DataModel):
    """The next piece of a tool call's arguments.

    This is a fragment of JSON, such as `{"path": "READ`, so it cannot be parsed by
    itself. It lets a frontend show something long, such as a file, being written.
    """

    type: Literal["tool_call_writing_delta"] = "tool_call_writing_delta"
    id: str
    json_fragment: str


class ToolCallWritingFinished(DataModel):
    """The model has stopped writing a tool call. It still must not be run.

    The call is only safe to run once the whole response has finished, because the
    response can still fail.
    """

    type: Literal["tool_call_writing_finished"] = "tool_call_writing_finished"
    id: str


class Usage(DataModel):
    """Tokens used by one request."""

    input_tokens: int
    """Everything we sent, including the cached part."""
    cached_input_tokens: int | None = None
    """The part of `input_tokens` read from the cache, usually billed for less. None if
    the provider did not say, which is not the same as 0."""
    cache_write_tokens: int | None = None
    """The part of `input_tokens` saved to the cache for next time. Some models bill
    extra for this."""
    output_tokens: int


class ResponseFinished(DataModel):
    """The response ended normally. `message` is what goes into the history."""

    type: Literal["response_finished"] = "response_finished"
    message: AssistantMessage
    stop_reason: Literal["done", "tool_calls", "max_tokens"]
    """`max_tokens` means the response was cut off, so it may be incomplete."""
    usage: Usage | None = None
    """None if the provider did not report it."""
    request_id: str | None = None
    """The provider's id for this request, which its support asks for. None if it did
    not send one, for example when the connection failed."""
    processing_seconds: float | None = None
    """How long the provider says it worked on the request. Compared with the time we
    measured, it shows how much was spent on the way there and back."""


class ResponseFailed(DataModel):
    """The request failed, possibly after some text had already arrived."""

    type: Literal["response_failed"] = "response_failed"
    error: str
    retryable: bool
    """True for temporary problems such as rate limits, False for a bad API key."""
    request_id: str | None = None
    """The provider's id for this request, which its support asks for. None if it did
    not send one, for example when the connection failed."""
    processing_seconds: float | None = None
    """How long the provider says it worked on the request. Compared with the time we
    measured, it shows how much was spent on the way there and back."""


# How a response ended: the last event of every stream. This is a plain assignment
# because isinstance() does not accept names made with `type X = ...`.
ResponseOutcome = ResponseFinished | ResponseFailed

# The events that open a block of the response, and the events that close one.
BlockStarted = ReasoningStarted | TextStarted | ToolCallWritingStarted
BlockFinished = ReasoningFinished | TextFinished | ToolCallWritingFinished


def create_ending(started: BlockStarted) -> BlockFinished:
    """The event that closes the block `started` opened.

    This is the only place that pairs them, so code that has to close blocks after a
    failure cannot get a pair wrong.
    """
    match started:
        case ReasoningStarted():
            return ReasoningFinished()
        case TextStarted():
            return TextFinished()
        case ToolCallWritingStarted():
            return ToolCallWritingFinished(id=started.id)


type ProviderEvent = Annotated[
    ReasoningStarted
    | ReasoningDelta
    | ReasoningFinished
    | TextStarted
    | TextDelta
    | TextFinished
    | ToolCallWritingStarted
    | ToolCallWritingDelta
    | ToolCallWritingFinished
    | ResponseOutcome,
    Field(discriminator="type"),
]
