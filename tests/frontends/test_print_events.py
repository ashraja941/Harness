from collections.abc import AsyncIterator

import pytest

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
from harness.ai.events import TextDelta, TextFinished, TextStarted, Usage
from harness.ai.messages import (
    AssistantMessage,
    TextBlock,
    ToolCallBlock,
    ToolResultMessage,
    UserMessage,
)
from harness.frontends.print_events import print_events
from harness.frontends.text import MAX_LINE_LENGTH


async def stream(*events: AgentEvent) -> AsyncIterator[AgentEvent]:
    for event in events:
        yield event


async def test_indents_whatever_is_inside_something_else(
    capsys: pytest.CaptureFixture[str],
) -> None:
    call = ToolCallBlock(id="call_1", name="read", arguments={"path": "a.txt"})
    result = ToolResultMessage(tool_call_id="call_1", content="No file", is_error=True)

    succeeded = await print_events(
        stream(
            RunStarted(),
            MessageAdded(message=UserMessage(content="Hi")),
            TurnStarted(number=1),
            RequestStarted(),
            TextStarted(),
            TextDelta(text=" look.\n"),
            TextFinished(),
            RequestFinished(usage=Usage(input_tokens=9, output_tokens=5)),
            MessageAdded(
                message=AssistantMessage(
                    provider="fake",
                    model="fake",
                    content=(TextBlock(text="Looking."), call),
                )
            ),
            ToolStarted(call=call),
            ToolFinished(result=result),
            TurnFinished(number=1),
            RunFinished(reason="done", turns=1),
        )
    )

    assert succeeded
    assert capsys.readouterr().out.splitlines() == [
        "RunStarted",
        "  MessageAdded                  user: Hi",
        "  TurnStarted                   1",
        "    RequestStarted",
        "      TextStarted",
        '        TextDelta               " look.\\n"',
        "      TextFinished",
        "    RequestFinished             9 tokens in, 5 out",
        '    MessageAdded                assistant: Looking. [read {"path": "a.txt"}]',
        '    ToolStarted                 read {"path": "a.txt"}',
        "    ToolFinished                error: No file",
        "  TurnFinished                  1",
        "RunFinished                     done, 1 turn",
    ]


async def test_long_or_strange_text_stays_on_one_safe_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    content = "one\n\x1b[31mtwo\x07 " + "x" * 500

    await print_events(stream(MessageAdded(message=UserMessage(content=content))))

    [line] = capsys.readouterr().out.splitlines()
    detail = line.removeprefix("MessageAdded").strip()
    assert detail.startswith("user: one [31mtwo xxx")
    assert detail.endswith("...")
    assert len(detail) == MAX_LINE_LENGTH


async def test_reports_a_run_that_did_not_finish(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The provider wrote the message, so it could contain control characters.
    message = "Lost \x1b\x07connection"
    error = ErrorInfo(kind="network", message=message, retryable=True)
    failed = RunFinished(reason="failed", turns=2, error=error)

    assert not await print_events(stream(RunStarted(), failed))
    out = capsys.readouterr().out
    assert "failed, 2 turns: Lost connection" in out
    # Below the events, the error in full, with what to do about it.
    assert out.endswith(f"\nError (network): Lost connection\n{error.hint}\n")


async def test_shows_a_retry_between_two_requests(
    capsys: pytest.CaptureFixture[str],
) -> None:
    error = ErrorInfo(kind="rate_limit", message="Slow down", retryable=True)

    await print_events(
        stream(
            TurnStarted(number=1),
            RequestStarted(),
            RequestFinished(error=error),
            RetryWaiting(attempt=1, max_retries=2, wait_seconds=1.234),
            RequestStarted(),
            RequestFinished(usage=Usage(input_tokens=9, output_tokens=5)),
            TurnFinished(number=1),
        )
    )

    assert capsys.readouterr().out.splitlines() == [
        "TurnStarted                     1",
        "  RequestStarted",
        "  RequestFinished               error: Slow down",
        "  RetryWaiting                  retry 1 of 2, in 1.2s",
        "  RequestStarted",
        "  RequestFinished               9 tokens in, 5 out",
        "TurnFinished                    1",
    ]


async def test_a_cancelled_run_is_not_shown_as_an_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    succeeded = await print_events(
        stream(
            RequestStarted(),
            RequestFinished(cancelled=True),
            RunFinished(reason="cancelled", turns=1),
        )
    )

    assert not succeeded
    output = capsys.readouterr().out
    assert "RequestFinished                 cancelled" in output
    assert "cancelled, 1 turn" in output
    assert "Error" not in output
