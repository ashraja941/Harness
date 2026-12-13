"""A provider that replays prepared responses instead of calling a model."""

import json
import re
from collections.abc import AsyncIterator, Iterable

from harness.ai.events import (
    ProviderEvent,
    ReasoningDelta,
    ReasoningFinished,
    ReasoningStarted,
    ResponseFailed,
    ResponseFinished,
    TextDelta,
    TextFinished,
    TextStarted,
    ToolCallWritingDelta,
    ToolCallWritingFinished,
    ToolCallWritingStarted,
)
from harness.ai.messages import (
    AssistantMessage,
    ReasoningBlock,
    TextBlock,
    ToolCallBlock,
)
from harness.ai.provider import ModelRequest


class FakeProvider:
    """Gives one prepared response per request, in order.

    `requests` records what was sent, so tests can check exactly what the model
    would have seen.
    """

    def __init__(self, responses: Iterable[AssistantMessage | ResponseFailed]) -> None:
        self._responses = list(responses)
        self.requests: list[ModelRequest] = []

    async def stream(self, request: ModelRequest) -> AsyncIterator[ProviderEvent]:
        self.requests.append(request)
        if not self._responses:
            raise RuntimeError("FakeProvider has no responses left")
        response = self._responses.pop(0)

        if isinstance(response, ResponseFailed):
            yield response
            return

        for block in response.content:
            if isinstance(block, ReasoningBlock):
                yield ReasoningStarted()
                for piece in _split_into_words(block.text):
                    yield ReasoningDelta(text=piece)
                yield ReasoningFinished()
            elif isinstance(block, TextBlock):
                yield TextStarted()
                for piece in _split_into_words(block.text):
                    yield TextDelta(text=piece)
                yield TextFinished()
            elif isinstance(block, ToolCallBlock):
                yield ToolCallWritingStarted(id=block.id, name=block.name)
                arguments = json.dumps(block.arguments)
                for start in range(0, len(arguments), 10):
                    fragment = arguments[start : start + 10]
                    yield ToolCallWritingDelta(id=block.id, json_fragment=fragment)
                yield ToolCallWritingFinished(id=block.id)

        yield ResponseFinished(
            message=response,
            stop_reason="tool_calls" if response.tool_calls else "done",
        )


def _split_into_words(text: str) -> list[str]:
    """Split text into pieces, like a real stream, without losing any spaces."""
    return re.findall(r"\s*\S+|\s+", text)
