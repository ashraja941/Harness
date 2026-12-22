"""The simplest frontend: print every event, so we can see all that happens."""

import json
from collections.abc import AsyncIterable

from harness.agent.events import (
    AgentEvent,
    MessageAdded,
    RequestFinished,
    RetryWaiting,
    RunFinished,
    ToolFinished,
    ToolStarted,
    TurnFinished,
    TurnStarted,
)
from harness.ai.errors import ErrorInfo
from harness.ai.events import (
    ReasoningDelta,
    TextDelta,
    ToolCallWritingDelta,
    ToolCallWritingStarted,
)
from harness.ai.messages import (
    AssistantMessage,
    Message,
    ToolCallBlock,
    ToolResultMessage,
)

DETAIL_COLUMN = 32
MAX_DETAIL_LENGTH = 80


async def print_events(events: AsyncIterable[AgentEvent]) -> bool:
    """Print each event as it arrives. Returns True if the run gave a final answer.

    Every Started event has a Finished event, so that is all we need to indent: go in
    after one, and come back out at the other.
    """
    depth = 0
    succeeded = False
    async for event in events:
        name = type(event).__name__
        if name.endswith("Finished"):
            depth -= 1
        line = ("  " * depth + name).ljust(DETAIL_COLUMN) + _shorten(_describe(event))
        print(line.rstrip(), flush=True)
        if name.endswith("Started"):
            depth += 1

        if isinstance(event, RunFinished):
            succeeded = event.reason == "done"
            if event.error:
                _print_error(event.error)
    return succeeded


def _print_error(error: ErrorInfo) -> None:
    """Explain a failure in full, below the event lines, which are cut short."""
    print(f"\nError ({error.kind}): {error.message}")
    print(error.hint)


def _describe(event: AgentEvent) -> str:
    """The part of an event that is worth showing. Empty if its name says it all."""
    match event:
        case TurnStarted() | TurnFinished():
            return str(event.number)
        case MessageAdded():
            return _describe_message(event.message)
        case ReasoningDelta() | TextDelta():
            # Quotes make spaces and line breaks at the edges of a piece visible.
            return json.dumps(event.text, ensure_ascii=False)
        case ToolCallWritingStarted():
            return event.name
        case ToolCallWritingDelta():
            return event.json_fragment
        case RequestFinished(error=ErrorInfo() as error):
            return f"error: {error.message}"
        case RequestFinished(cancelled=True):
            return "cancelled"
        case RequestFinished(usage=usage) if usage is not None:
            return f"{usage.input_tokens} tokens in, {usage.output_tokens} out"
        case RetryWaiting():
            return (
                f"retry {event.attempt} of {event.max_retries}, "
                f"in {event.wait_seconds:.1f}s"
            )
        case ToolStarted():
            return _describe_call(event.call)
        case ToolFinished():
            return _describe_result(event.result)
        case RunFinished():
            turns = "1 turn" if event.turns == 1 else f"{event.turns} turns"
            problem = f": {event.error.message}" if event.error else ""
            return f"{event.reason}, {turns}{problem}"
        case _:
            return ""


def _describe_message(message: Message) -> str:
    if isinstance(message, AssistantMessage):
        calls = [f"[{_describe_call(call)}]" for call in message.tool_calls]
        return " ".join(["assistant:", message.text, *calls])
    if isinstance(message, ToolResultMessage):
        return f"tool result: {_describe_result(message)}"
    return f"user: {message.content}"


def _describe_call(call: ToolCallBlock) -> str:
    return f"{call.name} {json.dumps(call.arguments, ensure_ascii=False)}"


def _describe_result(result: ToolResultMessage) -> str:
    return f"error: {result.content}" if result.is_error else result.content


def _shorten(text: str) -> str:
    """Fit text on one line.

    Control characters are removed, because text from a file or a model could contain
    codes that change how the terminal behaves.
    """
    printable = "".join(char if char.isprintable() else " " for char in text)
    line = " ".join(printable.split())
    if len(line) > MAX_DETAIL_LENGTH:
        return line[: MAX_DETAIL_LENGTH - 3] + "..."
    return line
