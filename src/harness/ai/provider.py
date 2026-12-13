"""The one thing every model provider must be able to do."""

from collections.abc import AsyncIterator
from typing import Protocol

from harness.ai.base import DataModel
from harness.ai.events import ProviderEvent
from harness.ai.messages import Message
from harness.ai.tools import ToolSpec


class ModelRequest(DataModel):
    """Everything the model will know when it responds. There is nothing else."""

    model: str
    system: str
    """Standing instructions, kept apart from the conversation."""
    messages: tuple[Message, ...]
    tools: tuple[ToolSpec, ...] = ()


class Provider(Protocol):
    """Sends a request to a model and streams back its response.

    Any class with a matching `stream` method counts; it does not need to inherit
    from this one.
    """

    def stream(self, request: ModelRequest) -> AsyncIterator[ProviderEvent]:
        """Stream one response, ending with ResponseFinished or ResponseFailed.

        Expected problems, such as a lost connection or a bad API key, are reported
        as ResponseFailed. An exception means there is a bug in our code.
        """
        ...
