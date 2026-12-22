from typing import get_args

from pydantic import TypeAdapter

from harness.agent.events import (
    AgentEvent,
    MessageAdded,
    RequestFinished,
    RequestStarted,
    RetryWaiting,
    RunFinished,
    RunStarted,
    ToolFinished,
    ToolStarted,
    TurnFinished,
    TurnStarted,
)
from harness.ai.errors import ErrorInfo
from harness.ai.events import (
    ProviderEvent,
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
from harness.ai.messages import (
    AssistantMessage,
    ToolCallBlock,
    ToolResultMessage,
    UserMessage,
)


def test_events_survive_json_round_trip() -> None:
    adapter: TypeAdapter[list[AgentEvent]] = TypeAdapter(list[AgentEvent])
    call = ToolCallBlock(id="call_1", name="read", arguments={"path": "README.md"})
    result = ToolResultMessage(tool_call_id="call_1", content="# Harness")
    events: list[AgentEvent] = [
        RunStarted(),
        MessageAdded(message=UserMessage(content="What does the README say?")),
        TurnStarted(number=1),
        RequestStarted(),
        ReasoningStarted(),
        ReasoningDelta(text="I should read it."),
        ReasoningFinished(),
        TextStarted(),
        TextDelta(text="Let me look."),
        TextFinished(),
        ToolCallWritingStarted(id="call_1", name="read"),
        ToolCallWritingDelta(id="call_1", json_fragment='{"path": "README.md"}'),
        ToolCallWritingFinished(id="call_1"),
        RequestFinished(
            error=ErrorInfo(kind="rate_limit", message="Slow down", retryable=True)
        ),
        RetryWaiting(attempt=1, max_retries=2, wait_seconds=1.2),
        RequestStarted(),
        RequestFinished(cancelled=True),
        RequestStarted(),
        RequestFinished(usage=Usage(input_tokens=9, output_tokens=5)),
        MessageAdded(
            message=AssistantMessage(provider="fake", model="fake", content=(call,))
        ),
        ToolStarted(call=call),
        ToolFinished(result=result),
        MessageAdded(message=result),
        TurnFinished(number=1),
        RunFinished(
            reason="failed",
            turns=1,
            error=ErrorInfo(kind="network", message="Lost connection", retryable=True),
        ),
    ]

    restored = adapter.validate_json(adapter.dump_json(events))

    assert restored == events


def test_every_started_event_has_a_finished_event() -> None:
    for event_type in (AgentEvent, ProviderEvent):
        union = get_args(event_type.__value__)[0]
        names = {event.__name__ for event in get_args(union)}
        started = {name for name in names if name.endswith("Started")}

        assert started, "found no events to check"
        for name in started:
            assert name.removesuffix("Started") + "Finished" in names
