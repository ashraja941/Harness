"""The session, used the way an application uses it: only through CodingSession."""

import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

import harness.coding.session
from harness.agent.commands import Waiting
from harness.agent.events import AgentEvent, RequestStarted, RunFinished
from harness.agent.retry import RetryPolicy
from harness.agent.tools import Tool, create_tool
from harness.ai.base import DataModel
from harness.ai.errors import ErrorInfo
from harness.ai.events import (
    ProviderEvent,
    ResponseFailed,
    TextDelta,
    TextStarted,
)
from harness.ai.messages import (
    AssistantBlock,
    AssistantMessage,
    TextBlock,
    ToolCallBlock,
    ToolResultMessage,
    UserMessage,
)
from harness.ai.provider import ModelRequest
from harness.ai.providers.fake import FakeProvider
from harness.coding.session import CodingSession, MissingKeyError
from harness.coding.settings import Settings
from harness.coding.tools.read import ReadOptions


def reply(*blocks: AssistantBlock) -> AssistantMessage:
    return AssistantMessage(provider="fake", model="fake", content=blocks)


class NoArguments(DataModel):
    pass


def create_ping_tool(name: str = "ping") -> Tool:
    async def ping(arguments: NoArguments) -> str:
        return "pong"

    return create_tool(name=name, description="", arguments=NoArguments, run=ping)


@pytest.fixture
def keys_used(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every key that a provider was created with. No real provider is created."""
    keys: list[str] = []

    def create_provider(key: str) -> FakeProvider:
        keys.append(key)
        return FakeProvider([])

    monkeypatch.setattr(harness.coding.session, "OpenAIProvider", create_provider)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    return keys


async def test_a_script_can_ask_twice(tmp_path: Path) -> None:
    provider = FakeProvider([reply(TextBlock(text="1")), reply(TextBlock(text="2"))])
    session = CodingSession.create(tmp_path, provider=provider)

    for prompt in ("first", "second"):
        events = [event async for event in session.run(prompt)]
        assert events[-1] == RunFinished(reason="done", turns=1)

    assert session.history == (
        UserMessage(content="first"),
        reply(TextBlock(text="1")),
        UserMessage(content="second"),
        reply(TextBlock(text="2")),
    )


async def test_cancel_stops_the_run(tmp_path: Path) -> None:
    provider = FakeProvider([reply(TextBlock(text="1"))])
    session = CodingSession.create(tmp_path, provider=provider)

    run = session.run("first")
    session.cancel()

    assert [event async for event in run][-1] == RunFinished(
        reason="cancelled", turns=1
    )


async def test_messages_sent_during_a_run_are_all_answered(tmp_path: Path) -> None:
    provider = FakeProvider([reply(TextBlock(text=text)) for text in "1234"])
    session = CodingSession.create(tmp_path, provider=provider)
    seen = []

    events: AsyncIterator[AgentEvent] | None = session.run("first")
    while events is not None:
        async for event in events:
            seen.append(event)
            if len(provider.requests) == 0 and isinstance(event, RequestStarted):
                session.follow_up("third")
                session.steer("second")
                assert session.waiting == Waiting(
                    steering=("second",), follow_ups=("third",)
                )
            if event == RunFinished(reason="done", turns=3):
                session.steer("too late")
        events = session.run_waiting()

    prompts = [m.content for m in session.history if isinstance(m, UserMessage)]
    assert prompts == ["first", "second", "third", "too late"]
    assert [record.event for record in session.trace.records] == seen


def test_waiting_messages_can_be_taken_back(tmp_path: Path) -> None:
    session = CodingSession.create(tmp_path, provider=FakeProvider([]))
    session.steer("a")

    assert session.take_waiting() == Waiting(steering=("a",))
    assert session.run_waiting() is None


async def test_every_run_is_recorded(tmp_path: Path) -> None:
    provider = FakeProvider([reply(TextBlock(text="1")), reply(TextBlock(text="2"))])
    session = CodingSession.create(tmp_path, provider=provider)

    events = [event async for event in session.run("first")]
    events += [event async for event in session.run("second")]

    assert [record.event for record in session.trace.records] == events


async def test_can_run_again_after_the_events_were_left_early(tmp_path: Path) -> None:
    provider = FakeProvider([reply(TextBlock(text="2"))])
    session = CodingSession.create(tmp_path, provider=provider)
    first = session.run("first")
    await anext(first)
    await first.aclose()

    events = [event async for event in session.run("second")]

    assert events[-1] == RunFinished(reason="done", turns=1)


async def test_can_run_again_after_an_unread_run_was_closed(tmp_path: Path) -> None:
    provider = FakeProvider([reply(TextBlock(text="1"))])
    session = CodingSession.create(tmp_path, provider=provider)

    await session.run("never read").aclose()
    session.steer("first")
    waiting = session.run_waiting()
    assert waiting is not None
    await waiting.aclose()
    assert session.waiting == Waiting(steering=("first",))
    assert session.trace.records == []

    events = session.run_waiting()
    assert events is not None
    seen = [event async for event in events]
    assert seen[-1] == RunFinished(reason="done", turns=1)
    assert [record.event for record in session.trace.records] == seen


async def test_leaving_early_closes_the_connection_at_once(tmp_path: Path) -> None:
    closed: list[bool] = []

    class OpenProvider:
        name = "open"

        async def stream(self, request: ModelRequest) -> AsyncIterator[ProviderEvent]:
            try:
                yield TextStarted()
                yield TextDelta(text="1")
            finally:
                closed.append(True)

    session = CodingSession.create(tmp_path, provider=OpenProvider())
    run = session.run("first")
    async for event in run:
        if isinstance(event, TextDelta):
            break

    await run.aclose()

    assert closed == [True]


async def test_built_in_and_extra_tools_both_work(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("inside")
    calls = reply(
        ToolCallBlock(id="1", name="read", arguments={"path": "a.txt"}),
        ToolCallBlock(id="2", name="ping", arguments={}),
    )
    provider = FakeProvider([calls, reply(TextBlock(text="Done"))])
    session = CodingSession.create(
        tmp_path, provider=provider, tools=[create_ping_tool()]
    )

    async for _ in session.run("go"):
        pass

    results = [m.content for m in session.history if isinstance(m, ToolResultMessage)]
    assert results == ["inside", "pong"]
    names = [tool.name for tool in provider.requests[0].tools]
    assert names == ["read", "find", "search", "ping"]


async def test_the_settings_file_is_used_unless_settings_are_given(
    home: Path, tmp_path: Path
) -> None:
    (home / ".harness").mkdir()
    (home / ".harness" / "settings.json").write_text(
        '{"model": "from-file", "effort": "high"}'
    )
    from_file = FakeProvider([reply(TextBlock(text="1"))])
    given = FakeProvider([reply(TextBlock(text="1"))])

    async for _ in CodingSession.create(tmp_path, provider=from_file).run("go"):
        pass
    async for _ in CodingSession.create(
        tmp_path, settings=Settings(model="given"), provider=given
    ).run("go"):
        pass

    assert from_file.requests[0].model == "from-file"
    assert from_file.requests[0].effort == "high"
    assert given.requests[0].model == "given"
    assert given.requests[0].effort is None


async def test_the_retry_settings_are_used(tmp_path: Path) -> None:
    failure = ResponseFailed(
        error=ErrorInfo(kind="overloaded", message="Busy", retryable=True)
    )
    provider = FakeProvider([failure, reply(TextBlock(text="Too late"))])
    settings = Settings(retry=RetryPolicy(max_retries=0))
    session = CodingSession(tmp_path, settings=settings, provider=provider)

    async for _ in session.run("go"):
        pass

    assert len(provider.requests) == 1


async def test_the_read_settings_are_used(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("hello", encoding="utf-8")
    call = ToolCallBlock(id="1", name="read", arguments={"path": "notes.txt"})
    provider = FakeProvider([reply(call), reply(TextBlock(text="done"))])
    settings = Settings(read=ReadOptions(line_numbers=True))
    session = CodingSession(tmp_path, settings=settings, provider=provider)

    async for _ in session.run("read it"):
        pass

    [result] = [m for m in session.history if isinstance(m, ToolResultMessage)]
    assert result.content == "1: hello"


def test_the_key_comes_from_the_env_file_and_stays_out_of_the_environment(
    tmp_path: Path, keys_used: list[str]
) -> None:
    (tmp_path / ".env").write_text(
        "# a comment\n\nOTHER=x\nOPENAI_API_KEY = 'from-file'\nOPENAI_API_KEY=second\n"
    )
    before = dict(os.environ)

    CodingSession.create(tmp_path)

    assert keys_used == ["from-file"]
    assert dict(os.environ) == before


def test_an_env_file_that_a_shell_can_load_too(
    tmp_path: Path, keys_used: list[str]
) -> None:
    (tmp_path / ".env").write_text("export OPENAI_API_KEY=from-file")

    CodingSession.create(tmp_path)

    assert keys_used == ["from-file"]


def test_an_env_file_from_a_windows_program(
    tmp_path: Path, keys_used: list[str]
) -> None:
    text = "OPENAI_API_KEY=from-file"
    (tmp_path / ".env").write_text(text, encoding="utf-8-sig")
    CodingSession.create(tmp_path)
    assert keys_used == ["from-file"]

    (tmp_path / ".env").write_text(text, encoding="utf-16")
    with pytest.raises(MissingKeyError, match="Save it as UTF-8"):
        CodingSession.create(tmp_path)


def test_the_environment_wins_over_the_env_file(
    tmp_path: Path, keys_used: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text("OPENAI_API_KEY=from-file")

    monkeypatch.setenv("OPENAI_API_KEY", "from-shell")
    CodingSession.create(tmp_path)

    assert keys_used == ["from-shell"]


def test_an_empty_variable_also_wins_over_the_env_file(
    tmp_path: Path, keys_used: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text("OPENAI_API_KEY=from-file")
    monkeypatch.setenv("OPENAI_API_KEY", "")

    with pytest.raises(MissingKeyError):
        CodingSession.create(tmp_path)


@pytest.mark.parametrize("env_file", [None, "", "OPENAI_API_KEY=", "OTHER=x"])
def test_a_missing_key_is_an_error(
    env_file: str | None, tmp_path: Path, keys_used: list[str]
) -> None:
    if env_file is not None:
        (tmp_path / ".env").write_text(env_file)

    with pytest.raises(MissingKeyError, match="OPENAI_API_KEY"):
        CodingSession.create(tmp_path)
