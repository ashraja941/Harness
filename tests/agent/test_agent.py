from collections.abc import Callable

import pytest
from pydantic import JsonValue

from harness.agent.agent import Agent
from harness.agent.commands import Cancel, FollowUp, Steer, Waiting
from harness.agent.events import (
    AgentEvent,
    MessageAdded,
    RequestStarted,
    RunFinished,
    RunStarted,
    ToolStarted,
    TurnStarted,
)
from harness.agent.loop import CANCEL_NOTE
from harness.agent.tools import Tool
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


READ_CALL = AssistantMessage(
    provider="fake",
    model="fake",
    content=(ToolCallBlock(id="call_1", name="read", arguments={}),),
)
READ_RESULT = ToolResultMessage(tool_call_id="call_1", content="# Harness")


def create_agent(
    provider: FakeProvider, history: tuple[Message, ...] = (), max_turns: int = 50
) -> Agent:
    async def read(arguments: dict[str, JsonValue]) -> str:
        return "# Harness"

    spec = ToolSpec(name="read", description="", parameters={})
    return Agent(
        provider=provider,
        model="fake",
        system="Be helpful.",
        tools=[Tool(spec=spec, run=read)],
        history=history,
        max_turns=max_turns,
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
        CANCEL_NOTE,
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


async def run_and_send(
    agent: Agent,
    when: Callable[[AgentEvent], bool],
    *commands: Cancel | Steer | FollowUp,
) -> list[AgentEvent]:
    """Run "go", and send the commands the first time an event matches."""
    events: list[AgentEvent] = []
    unsent = list(commands)
    async for event in agent.run("go"):
        events.append(event)
        if when(event):
            for command in unsent:
                agent.send(command)
            unsent.clear()
    assert not unsent, "no event matched"
    return events


async def test_steering_during_a_reply_goes_in_after_its_tools() -> None:
    provider = FakeProvider([READ_CALL, answer("Done.")])

    await run_and_send(
        create_agent(provider),
        lambda event: isinstance(event, RequestStarted),
        Steer(text="a"),
        Steer(text="b"),
    )

    assert provider.requests[1].messages == (
        UserMessage(content="go"),
        READ_CALL,
        READ_RESULT,
        UserMessage(content="a"),
        UserMessage(content="b"),
    )


async def test_steering_during_a_tool_goes_in_after_its_result() -> None:
    provider = FakeProvider([READ_CALL, answer("Done.")])

    await run_and_send(
        create_agent(provider),
        lambda event: isinstance(event, ToolStarted),
        Steer(text="a"),
    )

    assert provider.requests[1].messages[-2:] == (READ_RESULT, UserMessage(content="a"))


async def test_steering_goes_first_and_then_one_follow_up_after_each_answer() -> None:
    answers = [answer("1"), answer("2"), answer("3"), answer("4")]
    agent = create_agent(FakeProvider([READ_CALL, *answers]))

    events = await run_and_send(
        agent,
        lambda event: event == TurnStarted(number=2),
        FollowUp(text="b"),
        FollowUp(text="c"),
        Steer(text="a"),
    )

    assert agent.history[3:] == (
        answers[0],
        UserMessage(content="a"),
        answers[1],
        UserMessage(content="b"),
        answers[2],
        UserMessage(content="c"),
        answers[3],
    )
    assert events[-1] == RunFinished(reason="done", turns=5)
    assert agent.waiting == Waiting()


async def test_a_follow_up_does_not_go_in_while_the_agent_works() -> None:
    provider = FakeProvider([READ_CALL, answer("Done."), answer("More.")])

    await run_and_send(
        create_agent(provider),
        lambda event: isinstance(event, ToolStarted),
        FollowUp(text="later"),
    )

    assert provider.requests[1].messages[-1] == READ_RESULT
    assert provider.requests[2].messages[-1] == UserMessage(content="later")


async def test_only_a_follow_up_gets_turns_of_its_own() -> None:
    replies = [answer("Done."), READ_CALL, READ_CALL, READ_CALL]

    for command, turns in ((Steer(text="a"), 2), (FollowUp(text="a"), 3)):
        events = await run_and_send(
            create_agent(FakeProvider(replies), max_turns=2),
            lambda event: isinstance(event, RequestStarted),
            command,
        )
        assert events[-1] == RunFinished(reason="turn_limit", turns=turns)


async def test_messages_wait_after_a_cancel_and_can_be_taken_back() -> None:
    agent = create_agent(FakeProvider([]))

    await run_and_send(
        agent,
        lambda event: isinstance(event, RequestStarted),
        FollowUp(text="b"),
        Steer(text="a"),
        Cancel(),
    )

    waiting = Waiting(steering=("a",), follow_ups=("b",))
    assert agent.waiting == waiting
    assert agent.take_waiting() == waiting
    assert agent.waiting == Waiting()


async def test_a_message_sent_while_the_run_closes_goes_to_the_next_one() -> None:
    provider = FakeProvider([answer("One."), answer("Two."), answer("Three.")])
    agent = create_agent(provider)

    await run_and_send(
        agent, lambda event: isinstance(event, RunFinished), Steer(text="late")
    )
    assert agent.waiting == Waiting(steering=("late",))
    assert UserMessage(content="late") not in agent.history

    await finish(agent, "next")
    assert agent.history[-2:] == (UserMessage(content="late"), answer("Three."))


async def test_run_waiting_takes_one_message_and_steering_first() -> None:
    provider = FakeProvider([answer("One."), answer("Two.")])
    agent = create_agent(provider)
    agent.follow_up("b")
    agent.steer("a")

    events = agent.run_waiting()

    assert events is not None
    assert agent.waiting == Waiting(follow_ups=("b",))
    assert [event async for event in events][-1] == RunFinished(reason="done", turns=2)
    assert provider.requests[0].messages == (UserMessage(content="a"),)
    assert provider.requests[1].messages[-1] == UserMessage(content="b")
    assert agent.run_waiting() is None


async def test_run_waiting_loses_nothing_when_the_agent_is_busy() -> None:
    agent = create_agent(FakeProvider([]))
    run = agent.run("go")
    agent.steer("a")

    with pytest.raises(RuntimeError, match="already working"):
        agent.run_waiting()

    assert agent.waiting == Waiting(steering=("a",))
    await run.aclose()
