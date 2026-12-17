from collections.abc import AsyncIterator, Sequence

import pytest
from pydantic import JsonValue

from harness.agent.events import (
    AgentEvent,
    MessageAdded,
    RequestFinished,
    RunFinished,
    ToolFinished,
    ToolStarted,
)
from harness.agent.loop import run_loop
from harness.agent.tools import Tool, ToolError
from harness.ai.errors import ErrorInfo
from harness.ai.events import (
    ProviderEvent,
    ResponseFailed,
    ResponseFinished,
    TextDelta,
    TextStarted,
    ToolCallWritingStarted,
    Usage,
)
from harness.ai.messages import (
    AssistantBlock,
    AssistantMessage,
    Message,
    ReasoningBlock,
    TextBlock,
    ToolCallBlock,
    ToolResultMessage,
    UserMessage,
)
from harness.ai.provider import ModelRequest, Provider
from harness.ai.providers.fake import FakeProvider
from harness.ai.tools import ToolSpec

PROMPT = UserMessage(content="What does the README say?")


def reply(*blocks: AssistantBlock) -> AssistantMessage:
    return AssistantMessage(provider="fake", model="fake", content=blocks)


def call(name: str = "read", id: str = "call_1") -> ToolCallBlock:
    return ToolCallBlock(id=id, name=name, arguments={"path": "README.md"})


ANSWER = reply(TextBlock(text="It describes Harness."))
BAD_KEY = ErrorInfo(kind="auth", message="Bad key", retryable=False)
LOST = ErrorInfo(kind="network", message="Connection lost", retryable=True)


async def read(arguments: dict[str, JsonValue]) -> str:
    return f"contents of {arguments.pop('path')}"


async def missing(arguments: dict[str, JsonValue]) -> str:
    raise ToolError("No such file. Try list_files.")


async def crash(arguments: dict[str, JsonValue]) -> str:
    raise KeyError("oops")


TOOLS = [
    Tool(spec=ToolSpec(name=run.__name__, description="", parameters={}), run=run)
    for run in (read, missing, crash)
]


def assert_everything_is_closed(events: Sequence[AgentEvent]) -> None:
    """Check that each Started event is closed by its own Finished, inside out."""

    def identity(event: AgentEvent) -> tuple[str, object]:
        kind = type(event).__name__.removesuffix("Started").removesuffix("Finished")
        if isinstance(event, ToolStarted):
            return kind, event.call.id
        if isinstance(event, ToolFinished):
            return kind, event.result.tool_call_id
        return kind, getattr(event, "id", None) or getattr(event, "number", None)

    still_open: list[tuple[str, object]] = []
    for event in events:
        name = type(event).__name__
        if name.endswith("Started"):
            still_open.append(identity(event))
        elif name.endswith("Finished"):
            assert still_open, f"{name} without a start"
            assert still_open.pop() == identity(event)
    assert not still_open, f"never finished: {still_open}"


async def run(
    provider: Provider, history: Sequence[Message] = (), max_turns: int = 50
) -> list[AgentEvent]:
    """Do a run with the test tools, and check the start and end rule every time."""
    events = [
        event
        async for event in run_loop(
            provider=provider,
            model="fake",
            system="Be helpful.",
            tools=TOOLS,
            history=history,
            prompt=PROMPT.content,
            max_turns=max_turns,
        )
    ]
    assert_everything_is_closed(events)
    return events


def added(events: Sequence[AgentEvent]) -> list[Message]:
    return [event.message for event in events if isinstance(event, MessageAdded)]


async def test_complete_run_sends_the_documented_sequence() -> None:
    first = reply(ReasoningBlock(text="Read."), TextBlock(text="Looking."), call())

    events = await run(FakeProvider([first, reply(TextBlock(text="Done."))]))

    names = [type(event).__name__ for event in events]
    # One delta is enough here; how many there are depends on the provider.
    names = [n for i, n in enumerate(names) if i == 0 or n != names[i - 1]]
    assert names == [
        "RunStarted",
        "MessageAdded",
        "TurnStarted",
        "RequestStarted",
        "ReasoningStarted",
        "ReasoningDelta",
        "ReasoningFinished",
        "TextStarted",
        "TextDelta",
        "TextFinished",
        "ToolCallWritingStarted",
        "ToolCallWritingDelta",
        "ToolCallWritingFinished",
        "RequestFinished",
        "MessageAdded",
        "ToolStarted",
        "ToolFinished",
        "MessageAdded",
        "TurnFinished",
        "TurnStarted",
        "RequestStarted",
        "TextStarted",
        "TextDelta",
        "TextFinished",
        "RequestFinished",
        "MessageAdded",
        "TurnFinished",
        "RunFinished",
    ]
    assert events[-1] == RunFinished(reason="done", turns=2)


async def test_each_request_contains_everything_so_far() -> None:
    provider = FakeProvider([reply(call()), ANSWER])
    earlier = UserMessage(content="An earlier prompt")

    events = await run(provider, history=[earlier])

    result = ToolResultMessage(tool_call_id="call_1", content="contents of README.md")
    first, second = provider.requests
    assert first.messages == (earlier, PROMPT)
    assert second.messages == (earlier, PROMPT, reply(call()), result)
    assert first.system == "Be helpful."
    assert [tool.name for tool in first.tools] == ["read", "missing", "crash"]
    # What was reported is exactly what was sent, plus the final answer.
    assert (earlier, *added(events)) == (*second.messages, ANSWER)


async def test_history_passed_in_is_not_changed() -> None:
    history: list[Message] = [UserMessage(content="An earlier prompt")]

    await run(FakeProvider([ANSWER]), history=history)

    assert history == [UserMessage(content="An earlier prompt")]


async def test_usage_is_reported() -> None:
    usage = Usage(input_tokens=10, output_tokens=2)
    response = ResponseFinished(message=ANSWER, stop_reason="done", usage=usage)

    events = await run(FakeProvider([response]))

    assert RequestFinished(usage=usage) in events


async def test_request_details_are_passed_on() -> None:
    response = ResponseFinished(
        message=ANSWER, stop_reason="done", request_id="req_1", processing_seconds=0.5
    )
    failure = ResponseFailed(error=BAD_KEY, request_id="req_2")

    finished = await run(FakeProvider([response]))
    failed = await run(FakeProvider([failure]))

    assert RequestFinished(request_id="req_1", processing_seconds=0.5) in finished
    assert RequestFinished(error=BAD_KEY, request_id="req_2") in failed


@pytest.mark.parametrize(
    ("tool", "explanation"),
    [
        ("missing", "No such file. Try list_files."),
        ("crash", "The tool crashed. KeyError: 'oops'"),
        ("raed", "no tool named 'raed'. Available tools: read, missing, crash."),
    ],
)
async def test_tool_problems_go_to_the_model_and_the_run_continues(
    tool: str, explanation: str
) -> None:
    both = reply(call(tool, id="call_1"), call("read", id="call_2"))
    provider = FakeProvider([both, ANSWER])

    events = await run(provider)

    failed, worked = provider.requests[1].messages[-2:]
    assert isinstance(failed, ToolResultMessage)
    assert failed.tool_call_id == "call_1"
    assert failed.is_error
    assert explanation in failed.content
    assert worked == ToolResultMessage(
        tool_call_id="call_2", content="contents of README.md"
    )
    assert events[-1] == RunFinished(reason="done", turns=2)


async def test_tool_crash_details_are_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    await run(FakeProvider([reply(call("crash")), ANSWER]))

    assert "The crash tool crashed" in caplog.text
    assert "Traceback" in caplog.text


async def test_failed_request_stops_the_run() -> None:
    events = await run(FakeProvider([ResponseFailed(error=BAD_KEY)]))

    assert added(events) == [PROMPT]
    assert RequestFinished(error=BAD_KEY) in events
    assert events[-1] == RunFinished(reason="failed", turns=1, error=BAD_KEY)


class BrokenProvider:
    """Starts writing text and a tool call, then breaks in the chosen way."""

    def __init__(self, ending: Exception | ResponseFailed | None) -> None:
        self.ending = ending

    async def stream(self, request: ModelRequest) -> AsyncIterator[ProviderEvent]:
        yield TextStarted()
        yield TextDelta(text="Let me")
        yield ToolCallWritingStarted(id="call_1", name="read")
        if isinstance(self.ending, Exception):
            raise self.ending
        if self.ending is not None:
            yield self.ending


@pytest.mark.parametrize(
    ("ending", "error"),
    [
        (
            ValueError("bad data"),
            ErrorInfo(
                kind="unknown",
                message="The provider crashed. ValueError: bad data",
                retryable=False,
            ),
        ),
        (
            None,
            ErrorInfo(
                kind="broken_stream",
                message="The provider stopped without finishing its response.",
                retryable=True,
            ),
        ),
        (ResponseFailed(error=LOST), LOST),
    ],
)
async def test_broken_provider_still_leaves_everything_closed(
    ending: Exception | ResponseFailed | None, error: ErrorInfo
) -> None:
    events = await run(BrokenProvider(ending))

    assert added(events) == [PROMPT]
    assert events[-1] == RunFinished(reason="failed", turns=1, error=error)


async def test_cut_off_reply_does_not_run_its_tools() -> None:
    cut_off = ResponseFinished(message=reply(call()), stop_reason="max_tokens")

    events = await run(FakeProvider([cut_off]))

    assert not [event for event in events if isinstance(event, ToolStarted)]
    assert added(events) == [
        PROMPT,
        reply(call()),
        ToolResultMessage(
            tool_call_id="call_1",
            content="Not run: the reply was cut off.",
            is_error=True,
        ),
    ]
    assert events[-1] == RunFinished(reason="max_tokens", turns=1)


async def test_turn_limit_stops_a_model_that_never_finishes() -> None:
    provider = FakeProvider([reply(call()) for _ in range(5)])

    events = await run(provider, max_turns=3)

    assert len(provider.requests) == 3
    assert events[-1] == RunFinished(reason="turn_limit", turns=3)
