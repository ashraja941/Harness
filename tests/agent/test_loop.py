import asyncio
from collections.abc import AsyncIterator, Callable, Sequence

import pytest
from pydantic import JsonValue

from harness.agent.events import (
    AgentEvent,
    MessageAdded,
    RequestFinished,
    RequestStarted,
    RetryWaiting,
    RunFinished,
    ToolFinished,
    ToolStarted,
)
from harness.agent.loop import CANCEL_NOTE, run_loop
from harness.agent.retry import (
    DEFAULT_RETRY,
    LARGEST_JITTER,
    SMALLEST_JITTER,
    RetryPolicy,
)
from harness.agent.tools import Tool, ToolError
from harness.ai.errors import ErrorInfo
from harness.ai.events import (
    ProviderEvent,
    ReasoningDelta,
    ResponseFailed,
    ResponseFinished,
    TextDelta,
    TextFinished,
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


async def give_up(arguments: dict[str, JsonValue]) -> str:
    raise asyncio.CancelledError


async def no_text(arguments: dict[str, JsonValue]) -> str:
    return None  # type: ignore[return-value]


TOOLS = [
    Tool(spec=ToolSpec(name=run.__name__, description="", parameters={}), run=run)
    for run in (read, missing, crash, give_up, no_text)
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
    provider: Provider,
    history: Sequence[Message] = (),
    max_turns: int = 50,
    retry: RetryPolicy = DEFAULT_RETRY,
    slept: list[float] | None = None,
) -> list[AgentEvent]:
    """Do a run with the test tools, and check the start and end rule every time.

    Nothing really waits: each wait is added to `slept` instead.
    """

    async def sleep(seconds: float) -> None:
        if slept is not None:
            slept.append(seconds)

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
            retry=retry,
            sleep=sleep,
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
    assert [tool.name for tool in first.tools] == [tool.spec.name for tool in TOOLS]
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
        ("give_up", "The tool crashed. RuntimeError: It was cancelled from the inside"),
        ("no_text", "The tool crashed. ValidationError"),
        ("raed", "no tool named 'raed'. Available tools: read, missing, crash"),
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

    name = "fake"

    def __init__(self, ending: BaseException | ResponseFailed | None) -> None:
        self.ending = ending

    async def stream(self, request: ModelRequest) -> AsyncIterator[ProviderEvent]:
        yield TextStarted()
        yield TextDelta(text="Let me")
        yield ToolCallWritingStarted(id="call_1", name="read")
        if isinstance(self.ending, BaseException):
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
            asyncio.CancelledError(),
            ErrorInfo(
                kind="unknown",
                message="The provider crashed. RuntimeError: "
                "It was cancelled from the inside",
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
    ending: BaseException | ResponseFailed | None, error: ErrorInfo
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


def waits(events: Sequence[AgentEvent]) -> list[RetryWaiting]:
    return [event for event in events if isinstance(event, RetryWaiting)]


async def test_a_failed_request_is_sent_again_after_a_wait() -> None:
    provider = FakeProvider([ResponseFailed(error=LOST), ANSWER])
    slept: list[float] = []

    events = await run(provider, slept=slept)

    [waiting] = waits(events)
    assert waiting.attempt == 1
    assert waiting.max_retries == 2
    assert SMALLEST_JITTER <= waiting.wait_seconds <= LARGEST_JITTER
    assert slept == [waiting.wait_seconds]
    # The same request, sent twice, in the same turn.
    assert provider.requests[0] == provider.requests[1]
    assert added(events) == [PROMPT, ANSWER]
    assert events[-1] == RunFinished(reason="done", turns=1)


async def test_the_wait_comes_between_the_two_requests() -> None:
    events = await run(FakeProvider([ResponseFailed(error=LOST), ANSWER]))

    position = next(
        i for i, event in enumerate(events) if isinstance(event, RetryWaiting)
    )
    assert events[position - 1] == RequestFinished(error=LOST)
    assert events[position + 1] == RequestStarted()


async def test_the_run_fails_when_the_retries_run_out() -> None:
    provider = FakeProvider([ResponseFailed(error=LOST)] * 3)

    events = await run(provider)

    assert [waiting.attempt for waiting in waits(events)] == [1, 2]
    assert len(provider.requests) == 3
    assert added(events) == [PROMPT]
    assert events[-1] == RunFinished(reason="failed", turns=1, error=LOST)


async def test_the_providers_wait_is_used() -> None:
    busy = ErrorInfo(
        kind="rate_limit", message="Slow down", retryable=True, retry_after_seconds=7
    )
    slept: list[float] = []

    await run(FakeProvider([ResponseFailed(error=busy), ANSWER]), slept=slept)

    assert slept == [7]


@pytest.mark.parametrize(
    ("error", "retry"),
    [
        (BAD_KEY, RetryPolicy()),
        (LOST, RetryPolicy(max_retries=0)),
    ],
)
async def test_no_retry_when_it_cannot_help_or_is_turned_off(
    error: ErrorInfo, retry: RetryPolicy
) -> None:
    slept: list[float] = []

    events = await run(
        FakeProvider([ResponseFailed(error=error)]), retry=retry, slept=slept
    )

    assert waits(events) == []
    assert slept == []
    assert events[-1] == RunFinished(reason="failed", turns=1, error=error)


async def test_no_retry_once_part_of_the_reply_was_shown() -> None:
    slept: list[float] = []

    events = await run(BrokenProvider(ResponseFailed(error=LOST)), slept=slept)

    assert waits(events) == []
    assert slept == []
    assert events[-1] == RunFinished(reason="failed", turns=1, error=LOST)


async def test_each_request_gets_its_own_retries() -> None:
    provider = FakeProvider(
        [ResponseFailed(error=LOST), reply(call()), ResponseFailed(error=LOST), ANSWER]
    )

    events = await run(provider, retry=RetryPolicy(max_retries=1))

    assert [waiting.attempt for waiting in waits(events)] == [1, 1]
    assert events[-1] == RunFinished(reason="done", turns=2)


class StallingProvider:
    """Starts a reply, then waits forever, like a model that hangs."""

    name = "fake"

    def __init__(self) -> None:
        self.closed = False

    async def stream(self, request: ModelRequest) -> AsyncIterator[ProviderEvent]:
        try:
            yield TextStarted()
            yield TextDelta(text="It desc")
            await asyncio.Event().wait()
        finally:
            self.closed = True


async def run_and_cancel(
    provider: Provider,
    when: Callable[[AgentEvent], bool],
    later: bool = False,
    tools: Sequence[Tool] = TOOLS,
) -> list[AgentEvent]:
    """Cancel once an event matches: while it is handled, or `later`, when the loop is
    already waiting for something else."""
    cancel = asyncio.Event()
    events: list[AgentEvent] = []
    async with asyncio.timeout(5):
        async for event in run_loop(
            provider=provider,
            model="fake",
            system="Be helpful.",
            tools=tools,
            history=(),
            prompt=PROMPT.content,
            retry=RetryPolicy(first_wait_seconds=60, longest_wait_seconds=60),
            cancel=cancel,
        ):
            events.append(event)
            if when(event):
                if later:
                    asyncio.get_running_loop().call_later(0.01, cancel.set)
                else:
                    cancel.set()
    assert_everything_is_closed(events)
    return events


@pytest.mark.parametrize("later", [False, True])
async def test_cancel_stops_a_reply_and_closes_everything(later: bool) -> None:
    provider = StallingProvider()

    events = await run_and_cancel(
        provider, lambda event: isinstance(event, TextDelta), later
    )

    assert provider.closed
    note = UserMessage(content=CANCEL_NOTE)
    seen = reply(TextBlock(text="It desc"))
    assert events[-6:-2] == [
        TextFinished(),
        RequestFinished(cancelled=True),
        MessageAdded(message=seen),
        MessageAdded(message=note),
    ]
    assert events[-1] == RunFinished(reason="cancelled", turns=1)
    assert added(events) == [PROMPT, seen, note]


async def test_cancel_keeps_the_text_but_not_reasoning_or_tool_calls() -> None:
    first, second = TextBlock(text="Let me look."), TextBlock(text="Reading it.")
    answer = reply(ReasoningBlock(text="Hmm."), first, second, call())

    events = await run_and_cancel(
        FakeProvider([answer]), lambda event: isinstance(event, ToolCallWritingStarted)
    )

    assert added(events) == [
        PROMPT,
        reply(first, second),
        UserMessage(content=CANCEL_NOTE),
    ]


async def test_cancel_before_any_text_adds_only_the_note() -> None:
    answer = reply(ReasoningBlock(text="Hmm."), TextBlock(text="It is."))

    events = await run_and_cancel(
        FakeProvider([answer]), lambda event: isinstance(event, ReasoningDelta)
    )

    assert added(events) == [PROMPT, UserMessage(content=CANCEL_NOTE)]


async def test_cancel_stops_a_retry_wait() -> None:
    provider = FakeProvider([ResponseFailed(error=LOST), ANSWER])

    events = await run_and_cancel(
        provider, lambda event: isinstance(event, RetryWaiting), later=True
    )

    assert len(provider.requests) == 1
    assert RequestFinished(error=LOST) in events
    assert events[-1] == RunFinished(reason="cancelled", turns=1)


async def test_cancel_before_the_request_sends_nothing() -> None:
    provider = FakeProvider([ANSWER])

    events = await run_and_cancel(
        provider, lambda event: isinstance(event, RequestStarted)
    )

    assert provider.requests == []
    assert events[-1] == RunFinished(reason="cancelled", turns=1)


async def test_cancel_stops_the_running_tool_and_answers_every_call() -> None:
    cleaned_up = False

    async def hang(arguments: dict[str, JsonValue]) -> str:
        nonlocal cleaned_up
        try:
            await asyncio.Event().wait()
        finally:
            cleaned_up = True
        return "never"

    spec = ToolSpec(name="hang", description="", parameters={})
    calls = (call(), call("hang", "call_2"), call("read", "call_3"))
    provider = FakeProvider([reply(*calls), ANSWER])

    events = await run_and_cancel(
        provider,
        lambda event: isinstance(event, ToolStarted) and event.call.name == "hang",
        later=True,
        tools=[*TOOLS, Tool(spec=spec, run=hang)],
    )

    assert cleaned_up
    assert len(provider.requests) == 1
    assert added(events) == [
        PROMPT,
        reply(*calls),
        ToolResultMessage(tool_call_id="call_1", content="contents of README.md"),
        ToolResultMessage(
            tool_call_id="call_2", content="Cancelled by the user.", is_error=True
        ),
        ToolResultMessage(
            tool_call_id="call_3",
            content="Not run: cancelled by the user.",
            is_error=True,
        ),
        UserMessage(content=CANCEL_NOTE),
    ]
    started = [event.call.id for event in events if isinstance(event, ToolStarted)]
    assert started == ["call_1", "call_2"]
    assert events[-1] == RunFinished(reason="cancelled", turns=1)


async def test_a_tool_never_begins_if_the_cancel_came_first() -> None:
    ran = False

    async def change(arguments: dict[str, JsonValue]) -> str:
        nonlocal ran
        ran = True
        return "changed"

    spec = ToolSpec(name="change", description="", parameters={})

    events = await run_and_cancel(
        FakeProvider([reply(call("change"))]),
        lambda event: isinstance(event, ToolStarted),
        tools=[Tool(spec=spec, run=change)],
    )

    assert not ran
    assert events[-1] == RunFinished(reason="cancelled", turns=1)


async def test_cancel_after_the_whole_answer_changes_nothing() -> None:
    events = await run_and_cancel(
        FakeProvider([ANSWER]), lambda event: isinstance(event, RequestFinished)
    )

    assert added(events) == [PROMPT, ANSWER]
    assert events[-1] == RunFinished(reason="done", turns=1)
