"""The one thing every model provider must be able to do."""

from collections.abc import AsyncIterator
from typing import Literal, Protocol

from harness.ai.base import DataModel
from harness.ai.events import ProviderEvent
from harness.ai.messages import Message
from harness.ai.tools import ToolSpec

type Effort = Literal["low", "medium", "high"]


class ModelRequest(DataModel):
    """Everything we send for one response: what the model knows, and its settings."""

    model: str
    system: str
    """Standing instructions, kept apart from the conversation."""
    messages: tuple[Message, ...]
    tools: tuple[ToolSpec, ...] = ()
    effort: Effort | None = None
    """How hard the model should think. None uses the provider's default."""
    max_output_tokens: int | None = None
    """Cuts the response off at this length. None uses the provider's default."""


class Provider(Protocol):
    """Sends a request to a model and streams back its response.

    Any class with a matching `name` and `stream` counts; it does not need to inherit
    from this one.
    """

    name: str
    """Such as "openai". Goes in the `provider` field of each message it writes."""

    def stream(self, request: ModelRequest) -> AsyncIterator[ProviderEvent]:
        """Stream one response, ending with ResponseFinished or ResponseFailed.

        Expected problems, such as a lost connection or a bad API key, are reported
        as ResponseFailed. An exception means there is a bug in our code.
        """
        ...
