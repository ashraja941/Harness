from collections.abc import AsyncGenerator, AsyncIterator, Callable
from pathlib import Path

from harness.agent.agent import Agent
from harness.agent.events import AgentEvent, RunFinished, RunStarted
from harness.ai.errors import ErrorInfo
from harness.ai.events import ResponseFailed
from harness.ai.messages import AssistantMessage, TextBlock
from harness.ai.providers.fake import FakeProvider
from harness.coding.trace import TraceRecord, TraceRecorder


def create_clock(*times: float) -> Callable[[], float]:
    """A clock that gives these times, one per call."""
    remaining = list(times)
    return lambda: remaining.pop(0)


def create_agent(*responses: AssistantMessage | ResponseFailed) -> Agent:
    return Agent(provider=FakeProvider(responses), model="fake", system="Be helpful.")


async def consume(events: AsyncIterator[AgentEvent]) -> list[AgentEvent]:
    return [event async for event in events]


HELLO = AssistantMessage(
    provider="fake", model="fake", content=(TextBlock(text="Hi."),)
)


async def test_events_pass_through_unchanged() -> None:
    recorder = TraceRecorder()

    seen = await consume(recorder.watch(create_agent(HELLO).run("hello")))

    assert seen == [record.event for record in recorder.records]
    assert isinstance(seen[0], RunStarted)
    assert isinstance(seen[-1], RunFinished)


async def test_each_event_gets_the_time_since_the_start() -> None:
    async def two_events() -> AsyncGenerator[AgentEvent, None]:
        yield RunStarted()
        yield RunFinished(reason="done", turns=1)

    recorder = TraceRecorder(clock=create_clock(10.0, 10.5, 12.25))

    await consume(recorder.watch(two_events()))

    assert [record.seconds for record in recorder.records] == [0.5, 2.25]


async def test_a_failed_run_is_noticed() -> None:
    ok = TraceRecorder()
    await consume(ok.watch(create_agent(HELLO).run("hello")))
    broken = TraceRecorder()
    failure = ResponseFailed(
        error=ErrorInfo(kind="auth", message="Bad key", retryable=False)
    )
    await consume(broken.watch(create_agent(failure).run("hello")))

    assert not ok.failed
    assert broken.failed


async def test_the_file_reads_back_as_the_same_records(tmp_path: Path) -> None:
    recorder = TraceRecorder()
    await consume(recorder.watch(create_agent(HELLO).run("hello")))
    path = tmp_path / "traces" / "trace.jsonl"

    recorder.write(path)

    lines = path.read_text(encoding="utf-8").splitlines()
    assert [TraceRecord.model_validate_json(line) for line in lines] == recorder.records
