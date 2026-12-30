"""The agent loop: ask the model, run the tools it wants, and repeat until it is done.

See docs/events.md for the events this sends and the order they come in.
"""

import asyncio
import copy
import logging
import random
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from contextlib import aclosing
from dataclasses import dataclass

from harness.agent.cancel import StopSignal, until_cancelled, wait_unless_cancelled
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
from harness.agent.retry import (
    DEFAULT_RETRY,
    LARGEST_JITTER,
    SMALLEST_JITTER,
    RetryPolicy,
    retry_wait,
)
from harness.agent.tools import Tool, ToolError
from harness.ai.errors import ErrorInfo
from harness.ai.events import (
    BlockFinished,
    BlockStarted,
    ProviderEvent,
    ResponseFailed,
    ResponseOutcome,
    TextDelta,
    TextStarted,
    create_ending,
)
from harness.ai.messages import (
    AssistantMessage,
    Message,
    TextBlock,
    ToolCallBlock,
    ToolResultMessage,
    UserMessage,
)
from harness.ai.provider import Effort, ModelRequest, Provider

logger = logging.getLogger(__name__)

type Sleep = Callable[[float], Awaitable[None]]
"""Waits a number of seconds. Tests pass one that returns at once."""

CANCEL_NOTE = UserMessage(content="[The user stopped this run.]", source="harness")
"""Ends a cancelled run in the history, so the model knows why the work stopped."""

INTERRUPT_NOTE = UserMessage(
    content="[The user interrupted this to send a message.]", source="harness"
)
"""Comes after a turn that was interrupted, for the same reason."""


@dataclass(frozen=True)
class Additions:
    """What to add to the conversation between two turns."""

    messages: Sequence[UserMessage] = ()
    restart_turn_count: bool = False
    """True for a new task, which gets `max_turns` turns of its own."""


@dataclass(frozen=True)
class _Stopped:
    """The last thing a turn gives if a cancel or an interrupt stopped its work."""


type BetweenTurns = Callable[[bool], Additions]
"""Asked after a turn what to add before the next one. The argument is True if the model
has given its final answer, so the run ends unless there is a message to add."""


def add_nothing(ending: bool) -> Additions:
    return Additions()


async def run_loop(
    *,
    provider: Provider,
    model: str,
    system: str,
    tools: Sequence[Tool],
    history: Sequence[Message],
    prompt: str,
    max_turns: int = 50,
    effort: Effort | None = None,
    max_output_tokens: int | None = None,
    retry: RetryPolicy = DEFAULT_RETRY,
    sleep: Sleep = asyncio.sleep,
    stop: StopSignal | None = None,
    between_turns: BetweenTurns = add_nothing,
) -> AsyncGenerator[AgentEvent, None]:
    """Do one run: everything from one prompt until the agent stops.

    `history` is not changed. Each new message is reported with MessageAdded, and the
    caller adds it to the history it owns. `stop` can cancel the run, or interrupt only
    the turn: the run then goes on with the next one, if there is a message to add and
    `max_turns` allows it.

    `between_turns` is only asked when another turn can follow: not after a cancel, a
    failure, a reply that was cut off, or the last turn that `max_turns` allows.
    """
    if max_turns < 1:
        raise ValueError("max_turns must be at least 1")

    if stop is None:
        stop = StopSignal()
    tools_by_name = {tool.spec.name: tool for tool in tools}
    messages = list(history)

    yield RunStarted()
    user_message = UserMessage(content=prompt)
    messages.append(user_message)
    yield MessageAdded(message=user_message)

    turn = 0
    turns_left = max_turns
    while True:
        turn += 1
        turns_left -= 1
        yield TurnStarted(number=turn)
        request = ModelRequest(
            model=model,
            system=system,
            messages=tuple(messages),
            tools=tuple(tool.spec for tool in tools),
            effort=effort,
            max_output_tokens=max_output_tokens,
        )
        ending: RunFinished | None = None
        stopped = False
        events = _take_turn(turn, provider, request, tools_by_name, retry, sleep, stop)
        async with aclosing(events):
            async for event in events:
                if isinstance(event, RunFinished):
                    ending = event
                    continue
                if isinstance(event, _Stopped):
                    stopped = True
                    continue
                if isinstance(event, MessageAdded):
                    messages.append(event.message)
                yield event
        # The only place a turn ends, so every way out of one closes it.
        yield TurnFinished(number=turn)

        # Between two turns every tool call has its result, so messages can be added.
        additions = Additions()
        is_last = turns_left == 0 or (ending is not None and ending.reason != "done")
        if not is_last and not stop.cancelled:
            additions = between_turns(ending is not None)
            stop.clear_interrupt()  # What it was for has been taken now.

        if stopped:
            # An interrupt is for a message. If that was taken back, nothing is left to
            # go on with, so the run ends as after a cancel.
            nothing_to_say = not is_last and not additions.messages
            cancelled = stop.cancelled or nothing_to_say
            note = CANCEL_NOTE if cancelled else INTERRUPT_NOTE
            messages.append(note)
            yield MessageAdded(message=note)
            if cancelled:
                yield RunFinished(reason="cancelled", turns=turn)
                return
            if stop.cancelled:  # While the note was shown, so add nothing after it.
                additions = Additions()

        if is_last:
            yield ending or RunFinished(reason="turn_limit", turns=turn)
            return
        for message in additions.messages:
            messages.append(message)
            yield MessageAdded(message=message)
        if additions.restart_turn_count:
            turns_left = max_turns

        if ending is not None and not additions.messages:
            yield ending
            return


async def _take_turn(
    turn: int,
    provider: Provider,
    request: ModelRequest,
    tools: Mapping[str, Tool],
    retry: RetryPolicy,
    sleep: Sleep,
    stop: StopSignal,
) -> AsyncGenerator[AgentEvent | _Stopped, None]:
    """Do one turn: ask the model, then run the tools it asked for.

    If the run should stop after this turn, the last event is the RunFinished to send.
    It is held back by the caller until the turn has been closed.
    """
    # 1. Ask the model what to do, passing its events on as they arrive. A failed
    #    request may be sent again in here, so a failure is the last one.
    response: ResponseOutcome | None = None
    seen_texts: list[str] = []  # One for each block of text, in case of a cancel.
    events = _ask_model(provider, request, retry, sleep, stop.flag)
    async with aclosing(events):
        async for event in events:
            if isinstance(event, ResponseOutcome):
                response = event
                continue
            if isinstance(event, TextStarted):
                seen_texts.append("")
            elif isinstance(event, TextDelta) and seen_texts:
                seen_texts[-1] += event.text
            yield event

    # No response means the user stopped it. Keep the text they saw, so they can refer
    # to it. Reasoning and tool calls are dropped: half of one cannot be sent back.
    if response is None:
        blocks = tuple(TextBlock(text=text) for text in seen_texts if text)
        if blocks:
            yield MessageAdded(
                message=AssistantMessage(
                    provider=provider.name, model=request.model, content=blocks
                )
            )
        yield _Stopped()
        return

    if isinstance(response, ResponseFailed):
        yield RunFinished(reason="failed", turns=turn, error=response.error)
        return

    reply = response.message
    yield MessageAdded(message=reply)

    # 2. Stop if the reply was cut off. Its tool calls may be incomplete, so they
    #    must not run, but providers reject a history where a call has no result.
    if response.stop_reason == "max_tokens":
        for call in reply.tool_calls:
            yield MessageAdded(
                message=_error_result(call, "Not run: the reply was cut off.")
            )
        yield RunFinished(reason="max_tokens", turns=turn)
        return

    # 3. Stop if the model asked for nothing. This reply is the final answer.
    if not reply.tool_calls:
        yield RunFinished(reason="done", turns=turn)
        return

    # 4. Run the tools, one at a time. The next turn sends their results. After a
    #    cancel no tool starts, but every call still gets a result, as above.
    all_done = True
    for call in reply.tool_calls:
        if stop.flag.is_set():
            all_done = False
            yield MessageAdded(
                message=_error_result(call, "Not run: cancelled by the user.")
            )
            continue
        yield ToolStarted(call=call)
        result = None
        # Again, because the frontend may cancel while it shows ToolStarted.
        if not stop.flag.is_set():
            result = await _run_tool(call, tools, stop.flag)
        if result is None:
            all_done = False
            result = _error_result(call, "Cancelled by the user.")
        yield ToolFinished(result=result)
        yield MessageAdded(message=result)

    # 5. Stop here if the user cancelled while the tools ran. An interrupt that came
    #    after the last tool was done has stopped nothing, so the turn ends normally.
    if stop.cancelled or not all_done:
        yield _Stopped()


async def _ask_model(
    provider: Provider,
    request: ModelRequest,
    retry: RetryPolicy,
    sleep: Sleep,
    cancel: asyncio.Event,
) -> AsyncGenerator[AgentEvent | ResponseOutcome, None]:
    """Send the request until it works, or until trying again is no use.

    Each attempt is a request of its own, from RequestStarted to RequestFinished.
    The last item is the outcome of the last attempt, for the caller to act on. There
    is no outcome if the user cancelled first.
    """
    retries = 0
    while True:
        yield RequestStarted()
        response: ResponseOutcome | None = None
        streamed = False
        events = _stream_safely(provider, request, cancel)
        async with aclosing(events):
            async for event in events:
                if isinstance(event, ResponseOutcome):
                    response = event
                else:
                    streamed = True
                    yield event

        if response is None:
            yield RequestFinished(cancelled=True)
            return

        if not isinstance(response, ResponseFailed):
            yield RequestFinished(
                usage=response.usage,
                request_id=response.request_id,
                processing_seconds=response.processing_seconds,
            )
            yield response
            return

        yield RequestFinished(
            error=response.error,
            request_id=response.request_id,
            processing_seconds=response.processing_seconds,
        )
        # Never after part of a reply was shown: sending it again would show it twice.
        jitter = random.uniform(SMALLEST_JITTER, LARGEST_JITTER)
        wait = (
            None if streamed else retry_wait(retry, retries + 1, response.error, jitter)
        )
        if wait is None:
            yield response
            return

        retries += 1
        yield RetryWaiting(
            attempt=retries, max_retries=retry.max_retries, wait_seconds=wait
        )
        await wait_unless_cancelled(sleep(wait), cancel)
        if cancel.is_set():
            return


async def _run_tool(
    call: ToolCallBlock, tools: Mapping[str, Tool], cancel: asyncio.Event
) -> ToolResultMessage | None:
    """Run one tool. Every problem becomes a result the model can read and react to.

    None if the user cancelled first.
    """
    tool = tools.get(call.name)
    if tool is None:
        available = ", ".join(tools) or "none"
        return _error_result(
            call, f"There is no tool named {call.name!r}. Available tools: {available}."
        )

    try:
        # A copy, so that a tool cannot change the arguments stored in the history.
        work = tool.run(copy.deepcopy(call.arguments))
        content = await wait_unless_cancelled(work, cancel)
        if content is None and cancel.is_set():
            return None
        # Inside the `try`, because a tool can return something that is not text.
        result: dict[str, object] = {"tool_call_id": call.id, "content": content}
        return ToolResultMessage.model_validate(result)
    except ToolError as error:
        return _error_result(call, str(error))
    except Exception as error:
        logger.exception("The %s tool crashed", call.name)
        return _error_result(call, f"The tool crashed. {type(error).__name__}: {error}")


def _error_result(call: ToolCallBlock, explanation: str) -> ToolResultMessage:
    return ToolResultMessage(tool_call_id=call.id, content=explanation, is_error=True)


async def _stream_safely(
    provider: Provider, request: ModelRequest, cancel: asyncio.Event
) -> AsyncGenerator[ProviderEvent, None]:
    """Stream a response, making up for a provider that breaks its promises.

    Whatever the provider does, everything it started is finished, and the last event
    is a ResponseFinished or ResponseFailed. Only a cancel ends it without one.
    """
    response: ResponseOutcome | None = None
    unsent_endings: list[BlockFinished] = []
    try:
        events = until_cancelled(provider.stream(request), cancel)
        async with aclosing(events):
            async for event in events:
                if isinstance(event, ResponseOutcome):
                    response = event
                    continue

                if isinstance(event, BlockStarted):
                    unsent_endings.append(create_ending(event))
                elif event in unsent_endings:
                    unsent_endings.remove(event)
                yield event
    except Exception as error:
        logger.exception("The provider crashed")
        response = ResponseFailed(
            error=ErrorInfo(
                kind="unknown",
                message=f"The provider crashed. {type(error).__name__}: {error}",
                retryable=False,
            )
        )

    for ending in reversed(unsent_endings):
        yield ending
    if response is None and cancel.is_set():
        return
    yield response or ResponseFailed(
        error=ErrorInfo(
            kind="broken_stream",
            message="The provider stopped without finishing its response.",
            retryable=True,
        )
    )
