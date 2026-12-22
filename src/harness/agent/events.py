"""What the agent reports while it works. Frontends see these and nothing else.

There are three levels, each inside the one before:

    Run       everything that happens after one prompt
    Turn      one model reply, plus the tools it asked for
    Request   only the part where the model is responding

A turn usually has one request, plus one more for each retry, with RetryWaiting
between them.

See docs/events.md for a complete run, event by event. Two rules always hold:

- Every ...Started event is followed by its ...Finished event, even when something
  goes wrong. "Finished" means it stopped, not that it worked.
- Collecting every MessageAdded gives exactly the conversation history.
"""

from typing import Annotated, Literal

from pydantic import Field

from harness.ai.base import DataModel
from harness.ai.errors import ErrorInfo
from harness.ai.events import (
    ReasoningDelta,
    ReasoningFinished,
    ReasoningStarted,
    TextDelta,
    TextFinished,
    TextStarted,
    ToolCallWritingDelta,
    ToolCallWritingFinished,
    ToolCallWritingStarted,
    Usage,
)
from harness.ai.messages import Message, ToolCallBlock, ToolResultMessage


class RunStarted(DataModel):
    """The agent has started working on a prompt."""

    type: Literal["run_started"] = "run_started"


class RunFinished(DataModel):
    """The agent has stopped and is ready for another prompt."""

    type: Literal["run_finished"] = "run_finished"
    reason: Literal["done", "max_tokens", "turn_limit", "failed", "cancelled"]
    """Why it stopped. Only `done` means the model gave a final answer. `cancelled`
    means a frontend sent Cancel."""
    turns: int
    """How many turns were started."""
    error: ErrorInfo | None = None
    """What went wrong, when the reason is `failed`."""


class TurnStarted(DataModel):
    """The agent is about to ask the model what to do next."""

    type: Literal["turn_started"] = "turn_started"
    number: int
    """Counts from 1 within a run."""


class TurnFinished(DataModel):
    """The model has replied and any tools it asked for have run."""

    type: Literal["turn_finished"] = "turn_finished"
    number: int


class RequestStarted(DataModel):
    """The conversation is being sent to the model. Nothing has come back yet."""

    type: Literal["request_started"] = "request_started"


class RequestFinished(DataModel):
    """The model has stopped responding, whether or not it worked."""

    type: Literal["request_finished"] = "request_finished"
    usage: Usage | None = None
    """Tokens used, if the provider reported them."""
    error: ErrorInfo | None = None
    """What went wrong, or None if the response arrived or was cancelled."""
    cancelled: bool = False
    """True if a frontend sent Cancel before the response was complete. That is not an
    error, and the tokens used are unknown because the provider never got to say."""
    request_id: str | None = None
    """The provider's id for this request, if it sent one."""
    processing_seconds: float | None = None
    """How long the provider says it worked on the request, if it said."""


class RetryWaiting(DataModel):
    """The last request failed, and the agent will send it again after a wait.

    It comes between that request's RequestFinished, which has the error, and the
    next RequestStarted. It is a single moment, so it has no Finished event.
    """

    type: Literal["retry_waiting"] = "retry_waiting"
    attempt: int
    """Which retry this will be, counting from 1."""
    max_retries: int
    """How many retries are allowed for one request."""
    wait_seconds: float
    """How long the agent waits before sending the request again."""


class MessageAdded(DataModel):
    """A complete message was added to the history."""

    type: Literal["message_added"] = "message_added"
    message: Message


class ToolStarted(DataModel):
    """Our code is about to run a tool. The arguments are complete."""

    type: Literal["tool_started"] = "tool_started"
    call: ToolCallBlock


class ToolFinished(DataModel):
    """A tool has stopped running, whether or not it worked."""

    type: Literal["tool_finished"] = "tool_finished"
    result: ToolResultMessage


type AgentEvent = Annotated[
    RunStarted
    | RunFinished
    | TurnStarted
    | TurnFinished
    | RequestStarted
    | RequestFinished
    | RetryWaiting
    | ReasoningStarted
    | ReasoningDelta
    | ReasoningFinished
    | TextStarted
    | TextDelta
    | TextFinished
    | ToolCallWritingStarted
    | ToolCallWritingDelta
    | ToolCallWritingFinished
    | MessageAdded
    | ToolStarted
    | ToolFinished,
    Field(discriminator="type"),
]
