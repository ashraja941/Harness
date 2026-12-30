import asyncio
from collections.abc import AsyncIterator, Callable, Sequence

import pytest
from pydantic import JsonValue

from harness.agent.cancel import StopSignal
from harness.agent.events import (
    AgentEvent,
    MessageAdded,
    RequestFinished,
    RequestStarted,
    RetryWaiting,
    RunFinished,
    ToolFinished,
    ToolStarted,
    TurnFinished,
    TurnStarted,
)
from harness.agent.loop import (
    CANCEL_NOTE,
    Additions,
    BetweenTurns,
    add_nothing,
    run_loop,
)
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
    ResponseOutcome,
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
    return None  # type: ignore[return-value]  # a tool with a bug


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


async def test_request_details_are_passed_on() -> None:
    usage = Usage(input_tokens=10, output_tokens=2)
    response = ResponseFinished(
        message=ANSWER,
        stop_reason="done",
        usage=usage,
        request_id="req_1",
        processing_seconds=0.5,
    )
    failure = ResponseFailed(error=BAD_KEY, request_id="req_2")

    finished = await run(FakeProvider([response]))
    failed = await run(FakeProvider([failure]))

    assert (
        RequestFinished(usage=usage, request_id="req_1", processing_seconds=0.5)
        in finished
    )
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


async def test_the_run_fails_when_the_retries_run_out() -> None:
    provider = FakeProvider([ResponseFailed(error=LOST)] * 3)

    events = await run(provider)

    assert [waiting.attempt for waiting in waits(events)] == [1, 2]
    assert len(provider.requests) == 3
    assert added(events) == [PROMPT]
    assert events[-1] == RunFinished(reason="failed", turns=1, error=LOST)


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
    between_turns: BetweenTurns = add_nothing,
) -> list[AgentEvent]:
    """Cancel once an event matches: while it is handled, or `later`, when the loop is
    already waiting for something else."""
    stop = StopSignal()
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
            stop=stop,
            between_turns=between_turns,
        ):
            events.append(event)
            if when(event):
                if later:
                    asyncio.get_running_loop().call_later(0.01, stop.cancel)
                else:
                    stop.cancel()
    assert_everything_is_closed(events)
    return events


@pytest.mark.parametrize("later", [False, True])
async def test_cancel_stops_a_reply_and_closes_everything(later: bool) -> None:
    provider = StallingProvider()

    events = await run_and_cancel(
        provider, lambda event: isinstance(event, TextDelta), later
    )

    assert provider.closed
    seen = reply(TextBlock(text="It desc"))
    assert events[-6:-1] == [
        TextFinished(),
        RequestFinished(cancelled=True),
        MessageAdded(message=seen),
        TurnFinished(number=1),
        MessageAdded(message=CANCEL_NOTE),
    ]
    assert events[-1] == RunFinished(reason="cancelled", turns=1)
    assert added(events) == [PROMPT, seen, CANCEL_NOTE]


async def test_cancel_keeps_the_text_but_not_reasoning_or_tool_calls() -> None:
    first, second = TextBlock(text="Let me look."), TextBlock(text="Reading it.")
    answer = reply(ReasoningBlock(text="Hmm."), first, second, call())

    events = await run_and_cancel(
        FakeProvider([answer]), lambda event: isinstance(event, ToolCallWritingStarted)
    )

    assert added(events) == [
        PROMPT,
        reply(first, second),
        CANCEL_NOTE,
    ]


async def test_cancel_before_any_text_adds_only_the_note() -> None:
    answer = reply(ReasoningBlock(text="Hmm."), TextBlock(text="It is."))

    events = await run_and_cancel(
        FakeProvider([answer]), lambda event: isinstance(event, ReasoningDelta)
    )

    assert added(events) == [PROMPT, CANCEL_NOTE]


async def test_cancel_just_after_the_text_began_adds_no_empty_message() -> None:
    events = await run_and_cancel(
        FakeProvider([ANSWER]), lambda event: isinstance(event, TextStarted)
    )

    assert added(events) == [PROMPT, CANCEL_NOTE]


async def test_cancel_stops_a_retry_wait() -> None:
    provider = FakeProvider([ResponseFailed(error=LOST), ANSWER])

    events = await run_and_cancel(
        provider, lambda event: isinstance(event, RetryWaiting), later=True
    )

    assert len(provider.requests) == 1
    assert RequestFinished(error=LOST) in events
    assert events.count(RequestStarted()) == 1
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
        CANCEL_NOTE,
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


ALSO = UserMessage(content="Check the tests too")
TOO = UserMessage(content="And the docs")


class Adding:
    """Gives out one item each time it is asked, and remembers how it was asked."""

    def __init__(self, *items: Additions) -> None:
        self._items = list(items)
        self.asked: list[bool] = []

    def __call__(self, ending: bool) -> Additions:
        self.asked.append(ending)
        return self._items.pop(0) if self._items else Additions()


async def run_and_add(
    provider: Provider, adding: Adding, max_turns: int = 50
) -> list[AgentEvent]:
    events = [
        event
        async for event in run_loop(
            provider=provider,
            model="fake",
            system="Be helpful.",
            tools=TOOLS,
            history=(),
            prompt=PROMPT.content,
            max_turns=max_turns,
            between_turns=adding,
        )
    ]
    assert_everything_is_closed(events)
    return events


async def test_messages_are_added_between_the_results_and_the_next_request() -> None:
    provider = FakeProvider([reply(call()), ANSWER])
    adding = Adding(Additions([ALSO, TOO]))

    events = await run_and_add(provider, adding)

    result = ToolResultMessage(tool_call_id="call_1", content="contents of README.md")
    assert provider.requests[1].messages == (PROMPT, reply(call()), result, ALSO, TOO)
    assert added(events) == [PROMPT, reply(call()), result, ALSO, TOO, ANSWER]
    place = events.index(MessageAdded(message=ALSO))
    assert events[place - 1] == TurnFinished(number=1)
    assert events[place + 2] == TurnStarted(number=2)
    assert adding.asked == [False, True]


async def test_a_message_after_the_final_answer_keeps_the_run_going() -> None:
    second = reply(TextBlock(text="The tests pass."))
    provider = FakeProvider([ANSWER, second])

    events = await run_and_add(provider, Adding(Additions([ALSO])))

    assert added(events) == [PROMPT, ANSWER, ALSO, second]
    ends = [event for event in events if isinstance(event, RunFinished)]
    assert ends == [RunFinished(reason="done", turns=2)]


@pytest.mark.parametrize(("restart", "turns"), [(False, 3), (True, 4)])
async def test_only_a_new_task_restarts_the_turn_count(
    restart: bool, turns: int
) -> None:
    provider = FakeProvider([reply(call()) for _ in range(9)])
    adding = Adding(Additions([ALSO], restart_turn_count=restart))

    events = await run_and_add(provider, adding, max_turns=3)

    assert events[-1] == RunFinished(reason="turn_limit", turns=turns)


@pytest.mark.parametrize(
    ("last", "reason"),
    [
        (ANSWER, "done"),
        (reply(call()), "turn_limit"),
        (ResponseFailed(error=BAD_KEY), "failed"),
        (ResponseFinished(message=ANSWER, stop_reason="max_tokens"), "max_tokens"),
    ],
)
async def test_nothing_is_added_when_no_turn_can_follow(
    last: AssistantMessage | ResponseOutcome, reason: str
) -> None:
    adding = Adding()
    # Only the first two end because of the limit. The others must stop before it.
    max_turns = 1 if reason in ("done", "turn_limit") else 50

    events = await run_and_add(FakeProvider([last]), adding, max_turns=max_turns)

    assert adding.asked == []
    end = events[-1]
    assert isinstance(end, RunFinished) and end.reason == reason


async def test_cancel_after_the_last_tool_ends_the_run_in_that_turn() -> None:
    events = await run_and_cancel(
        FakeProvider([reply(call())]), lambda event: isinstance(event, ToolFinished)
    )

    assert added(events)[-1] == CANCEL_NOTE
    assert events[-1] == RunFinished(reason="cancelled", turns=1)


def test_clearing_an_interrupt_never_undoes_a_cancel() -> None:
    stop = StopSignal()
    stop.interrupt()
    stop.clear_interrupt()
    assert not stop.flag.is_set()

    stop.cancel()
    stop.clear_interrupt()
    assert stop.flag.is_set()


async def test_nothing_is_added_after_a_cancel() -> None:
    """Also when the final answer was already there, so the run still ends as done."""
    adding = Adding(Additions([ALSO]))

    events = await run_and_cancel(
        FakeProvider([ANSWER]),
        lambda event: isinstance(event, TurnFinished),
        between_turns=adding,
    )

    assert adding.asked == []
    assert events[-1] == RunFinished(reason="done", turns=1)
