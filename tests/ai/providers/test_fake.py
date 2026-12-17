import pytest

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
)
from harness.ai.messages import (
    AssistantMessage,
    ReasoningBlock,
    TextBlock,
    ToolCallBlock,
    UserMessage,
)
from harness.ai.provider import ModelRequest, Provider
from harness.ai.providers.fake import FakeProvider

REQUEST = ModelRequest(
    model="fake", system="Be helpful.", messages=(UserMessage(content="hi"),)
)


async def collect(provider: Provider) -> list[ProviderEvent]:
    return [event async for event in provider.stream(REQUEST)]


async def test_streams_a_response_in_pieces() -> None:
    message = AssistantMessage(
        provider="fake",
        model="fake",
        content=(
            ReasoningBlock(text="Read it."),
            TextBlock(text="Let me look."),
            ToolCallBlock(id="call_1", name="read", arguments={"path": "README.md"}),
        ),
    )

    events = await collect(FakeProvider([message]))

    assert events == [
        ReasoningStarted(),
        ReasoningDelta(text="Read"),
        ReasoningDelta(text=" it."),
        ReasoningFinished(),
        TextStarted(),
        TextDelta(text="Let"),
        TextDelta(text=" me"),
        TextDelta(text=" look."),
        TextFinished(),
        ToolCallWritingStarted(id="call_1", name="read"),
        ToolCallWritingDelta(id="call_1", json_fragment='{"path": "'),
        ToolCallWritingDelta(id="call_1", json_fragment='README.md"'),
        ToolCallWritingDelta(id="call_1", json_fragment="}"),
        ToolCallWritingFinished(id="call_1"),
        ResponseFinished(message=message, stop_reason="tool_calls"),
    ]


async def test_deltas_add_up_to_the_exact_text() -> None:
    text = "  One line.\n\n    indented\n"
    message = AssistantMessage(
        provider="fake", model="fake", content=(TextBlock(text=text),)
    )

    events = await collect(FakeProvider([message]))

    assert "".join(e.text for e in events if isinstance(e, TextDelta)) == text
    assert events[-1] == ResponseFinished(message=message, stop_reason="done")


async def test_hidden_reasoning_starts_and_finishes_without_pieces() -> None:
    message = AssistantMessage(
        provider="fake", model="fake", content=(ReasoningBlock(text=""),)
    )

    events = await collect(FakeProvider([message]))

    assert events[:-1] == [ReasoningStarted(), ReasoningFinished()]


async def test_records_requests_and_replays_failures() -> None:
    failure = ResponseFailed(
        error=ErrorInfo(kind="rate_limit", message="Slow down", retryable=True)
    )
    provider = FakeProvider([failure])

    assert await collect(provider) == [failure]
    assert provider.requests == [REQUEST]


async def test_running_out_of_responses_is_a_bug_in_the_test() -> None:
    with pytest.raises(RuntimeError, match="no responses left"):
        await collect(FakeProvider([]))
