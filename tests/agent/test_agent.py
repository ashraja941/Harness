from collections.abc import AsyncGenerator

import pytest
from pydantic import JsonValue

from harness.agent.agent import Agent
from harness.agent.commands import Cancel
from harness.agent.events import MessageAdded, RunFinished, RunStarted, TurnStarted
from harness.agent.loop import CANCEL_NOTE
from harness.agent.tools import Tool
from harness.ai.errors import ErrorInfo
from harness.ai.events import ResponseFailed
from harness.ai.messages import (
    AssistantMessage,
    Message,
    TextBlock,
    ToolCallBlock,
    ToolResultMessage,
    UserMessage,
)
from harness.ai.providers.fake import FakeProvider
from harness.ai.tools import ToolSpec


def answer(text: str) -> AssistantMessage:
    return AssistantMessage(
        provider="fake", model="fake", content=(TextBlock(text=text),)
    )


def create_agent(provider: FakeProvider, history: tuple[Message, ...] = ()) -> Agent:
    async def read(arguments: dict[str, JsonValue]) -> str:
        return "# Harness"

    spec = ToolSpec(name="read", description="", parameters={})
    return Agent(
        provider=provider,
        model="fake",
        system="Be helpful.",
        tools=[Tool(spec=spec, run=read)],
        history=history,
    )


async def finish(agent: Agent, prompt: str) -> None:
    async for _ in agent.run(prompt):
        pass


def test_two_tools_cannot_have_the_same_name() -> None:
    async def run(arguments: dict[str, JsonValue]) -> str:
        return ""

    tool = Tool(spec=ToolSpec(name="read", description="", parameters={}), run=run)
    with pytest.raises(ValueError, match="'read'"):
        Agent(provider=FakeProvider([]), model="fake", system="", tools=[tool, tool])


async def test_second_run_remembers_the_first() -> None:
    provider = FakeProvider([answer("One."), answer("Two.")])
    agent = create_agent(provider)

    await finish(agent, "first")
    await finish(agent, "second")

    assert provider.requests[1].messages == (
        UserMessage(content="first"),
        answer("One."),
        UserMessage(content="second"),
    )
    assert agent.history == (*provider.requests[1].messages, answer("Two."))


async def test_history_is_up_to_date_when_each_message_arrives() -> None:
    call = ToolCallBlock(id="call_1", name="read", arguments={})
    asks = AssistantMessage(provider="fake", model="fake", content=(call,))
    agent = create_agent(FakeProvider([asks, answer("Done.")]))
    added: list[Message] = []

    async for event in agent.run("go"):
        if isinstance(event, MessageAdded):
            added.append(event.message)
        assert agent.history == tuple(added)

    assert added == [
        UserMessage(content="go"),
        asks,
        ToolResultMessage(tool_call_id="call_1", content="# Harness"),
        answer("Done."),
    ]


async def test_can_start_from_an_existing_history() -> None:
    earlier = (UserMessage(content="first"), answer("One."))
    provider = FakeProvider([answer("Two.")])
    agent = create_agent(provider, history=earlier)

    await finish(agent, "second")

    assert provider.requests[0].messages == (*earlier, UserMessage(content="second"))


async def test_only_one_run_at_a_time() -> None:
    agent = create_agent(FakeProvider([answer("One."), answer("Two.")]))
    first = agent.run("first")
    assert await anext(first) == RunStarted()

    with pytest.raises(RuntimeError, match="already working"):
        await finish(agent, "second")

    # Being refused does not disturb the run that is in progress.
    events = [event async for event in first]
    assert events[-1] == RunFinished(reason="done", turns=1)
    assert agent.history == (UserMessage(content="first"), answer("One."))


async def test_cancel_still_works_after_a_second_run_was_refused() -> None:
    agent = create_agent(FakeProvider([answer("One.")]))
    first = agent.run("first")
    await anext(first)  # From here on, the first run holds its own cancel flag.

    with pytest.raises(RuntimeError, match="already working"):
        agent.run("second")
    agent.cancel()

    events = [event async for event in first]
    assert events[-1] == RunFinished(reason="cancelled", turns=1)


async def test_can_run_again_after_the_events_were_left_early() -> None:
    agent = create_agent(FakeProvider([answer("Two.")]))
    first = agent.run("first")
    await anext(first)
    assert isinstance(first, AsyncGenerator)
    await first.aclose()

    await finish(agent, "second")

    assert agent.history == (UserMessage(content="second"), answer("Two."))


async def test_can_run_again_after_a_failure() -> None:
    failure = ResponseFailed(
        error=ErrorInfo(kind="auth", message="Bad key", retryable=False)
    )
    agent = create_agent(FakeProvider([failure, answer("Back.")]))

    await finish(agent, "first")
    await finish(agent, "second")

    assert agent.history == (
        UserMessage(content="first"),
        UserMessage(content="second"),
        answer("Back."),
    )


async def test_a_cancelled_run_is_remembered_and_the_next_one_works() -> None:
    provider = FakeProvider([answer("Back.")])
    agent = create_agent(provider)

    events = []
    async for event in agent.run("first"):
        events.append(event)
        if isinstance(event, TurnStarted):
            agent.send(Cancel())
    await finish(agent, "second")

    assert events[-1] == RunFinished(reason="cancelled", turns=1)
    assert agent.history == (
        UserMessage(content="first"),
        UserMessage(content=CANCEL_NOTE),
        UserMessage(content="second"),
        answer("Back."),
    )


async def test_cancel_works_before_the_first_event_is_read() -> None:
    provider = FakeProvider([answer("One.")])
    agent = create_agent(provider)

    run = agent.run("first")
    agent.cancel()
    events = [event async for event in run]

    assert events[-1] == RunFinished(reason="cancelled", turns=1)
    assert answer("One.") not in agent.history


async def test_cancel_when_nothing_is_running_is_ignored() -> None:
    agent = create_agent(FakeProvider([answer("One.")]))

    agent.cancel()
    await finish(agent, "first")

    assert agent.history == (UserMessage(content="first"), answer("One."))
