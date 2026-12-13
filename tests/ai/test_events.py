from pydantic import TypeAdapter

from harness.ai.events import (
    ProviderEvent,
    ResponseFailed,
    ResponseFinished,
    TextDelta,
    ToolCallWriting,
    Usage,
)
from harness.ai.messages import AssistantMessage, TextBlock, ToolCallBlock


def test_events_survive_json_round_trip() -> None:
    adapter: TypeAdapter[list[ProviderEvent]] = TypeAdapter(list[ProviderEvent])
    message = AssistantMessage(
        content=(
            TextBlock(text="Let me look."),
            ToolCallBlock(id="call_1", name="read", arguments={"path": "README.md"}),
        )
    )
    events: list[ProviderEvent] = [
        TextDelta(text="Let me look."),
        ToolCallWriting(id="call_1", name="read"),
        ResponseFinished(
            message=message,
            stop_reason="tool_calls",
            usage=Usage(input_tokens=120, cached_input_tokens=100, output_tokens=15),
        ),
        ResponseFailed(error="Rate limited", retryable=True),
    ]

    restored = adapter.validate_json(adapter.dump_json(events))

    assert restored == events
