from pydantic import TypeAdapter

from harness.ai.errors import ErrorInfo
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
    Usage,
    create_ending,
)
from harness.ai.messages import AssistantMessage, TextBlock, ToolCallBlock


def test_events_survive_json_round_trip() -> None:
    adapter: TypeAdapter[list[ProviderEvent]] = TypeAdapter(list[ProviderEvent])
    message = AssistantMessage(
        provider="fake",
        model="fake",
        content=(
            TextBlock(text="Let me look."),
            ToolCallBlock(id="call_1", name="read", arguments={"path": "README.md"}),
        ),
    )
    events: list[ProviderEvent] = [
        ReasoningStarted(),
        ReasoningDelta(text="I should read it."),
        ReasoningFinished(),
        TextStarted(),
        TextDelta(text="Let me look."),
        TextFinished(),
        ToolCallWritingStarted(id="call_1", name="read"),
        ToolCallWritingDelta(id="call_1", json_fragment='{"path": "README.md"}'),
        ToolCallWritingFinished(id="call_1"),
        ResponseFinished(
            message=message,
            stop_reason="tool_calls",
            usage=Usage(
                input_tokens=120,
                cached_input_tokens=100,
                cache_write_tokens=20,
                output_tokens=15,
            ),
        ),
        ResponseFailed(
            error=ErrorInfo(kind="rate_limit", message="Slow down", retryable=True)
        ),
    ]

    restored = adapter.validate_json(adapter.dump_json(events))

    assert restored == events


def test_each_block_is_closed_by_its_own_ending() -> None:
    assert create_ending(ReasoningStarted()) == ReasoningFinished()
    assert create_ending(TextStarted()) == TextFinished()
    assert create_ending(
        ToolCallWritingStarted(id="call_1", name="read")
    ) == ToolCallWritingFinished(id="call_1")
