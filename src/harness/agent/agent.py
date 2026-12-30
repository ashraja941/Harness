"""The agent: remembers the conversation and starts runs."""

from collections.abc import AsyncGenerator, Sequence
from contextlib import aclosing

from harness.agent.cancel import StopSignal
from harness.agent.commands import Cancel, FollowUp, Interrupt, Steer, Waiting
from harness.agent.events import AgentEvent, MessageAdded
from harness.agent.loop import Additions, run_loop
from harness.agent.retry import DEFAULT_RETRY, RetryPolicy
from harness.agent.run_events import RunEvents
from harness.agent.tools import Tool
from harness.ai.messages import Message, UserMessage
from harness.ai.provider import Effort, Provider


class Agent:
    """One conversation with a model.

    The loop does a single run and forgets it. This keeps the history, so that each
    run knows about the ones before it.
    """

    def __init__(
        self,
        *,
        provider: Provider,
        model: str,
        system: str,
        tools: Sequence[Tool] = (),
        history: Sequence[Message] = (),
        max_turns: int = 50,
        effort: Effort | None = None,
        max_output_tokens: int | None = None,
        retry: RetryPolicy = DEFAULT_RETRY,
    ) -> None:
        names = [tool.spec.name for tool in tools]
        for name in names:
            if names.count(name) > 1:
                raise ValueError(f"There are two tools with the name {name!r}")

        self._provider = provider
        self._model = model
        self._system = system
        self._tools = tuple(tools)
        self._history = list(history)
        self._max_turns = max_turns
        self._effort = effort
        self._max_output_tokens = max_output_tokens
        self._retry = retry
        self._running = False
        self._stop = StopSignal()
        self._steering: list[str] = []
        self._follow_ups: list[str] = []
        self._taken: list[tuple[list[str], str]] = []
        """Messages that the run has taken but not added yet, and the list each one
        waited in. If the run ends first, they go back."""

    @property
    def history(self) -> tuple[Message, ...]:
        """Every message so far. It only grows, through MessageAdded events."""
        return tuple(self._history)

    def run(self, prompt: str) -> RunEvents:
        """Work on a prompt until the agent stops, reporting everything it does.

        Read the events to the end: the work only moves forward as they are read. Until
        they end or are closed, the agent is busy and refuses another run, even if none
        was read.
        """
        if self._running:
            raise RuntimeError("The agent is already working on a prompt")

        # Not in `_work`, which only begins when the first event is read. `cancel` has
        # to work before that.
        self._running = True
        self._stop = StopSignal()  # A new one, so an old cancel cannot stop it.

        return RunEvents(self._work(prompt), if_unread=self._end_run)

    def run_waiting(self) -> RunEvents | None:
        """Start a run with the oldest waiting message, or return None if there is none.

        Call it after a run, for a message that came too late for it. Steering goes
        before follow-ups, and the other messages keep waiting for their turn. If the
        events are closed before the message is added, it waits again.
        """
        messages = self._steering or self._follow_ups
        if not messages:
            return None
        events = self.run(messages[0])  # Before taking it, because this can raise.
        self._take(messages)
        return events

    async def _work(self, prompt: str) -> AsyncGenerator[AgentEvent, None]:
        try:
            events = run_loop(
                provider=self._provider,
                model=self._model,
                system=self._system,
                tools=self._tools,
                history=self._history,
                prompt=prompt,
                max_turns=self._max_turns,
                effort=self._effort,
                max_output_tokens=self._max_output_tokens,
                retry=self._retry,
                stop=self._stop,
                between_turns=self._take_next,
            )
            async with aclosing(events):
                async for event in events:
                    # Before passing it on, so the history is never behind the frontend.
                    if isinstance(event, MessageAdded):
                        self._history.append(event.message)
                        added = event.message
                        # Taken messages are added in order, before any new prompt.
                        if isinstance(added, UserMessage) and added.source == "user":
                            del self._taken[:1]
                    yield event
        finally:
            await self._end_run()

    def _take(self, messages: list[str]) -> str:
        """Take the first message of a waiting list, for the run to add."""
        text = messages.pop(0)
        self._taken.append((messages, text))
        return text

    async def _end_run(self) -> None:
        self._running = False
        for messages, text in reversed(self._taken):
            messages.insert(0, text)
        self._taken.clear()

    def cancel(self) -> None:
        """Stop the run that is going, if there is one.

        This returns at once. Keep reading the events: the run still closes everything
        it started, and ends with the reason `cancelled`, or `done` if the final answer
        was already complete.
        """
        if self._running:
            self._stop.cancel()

    def interrupt(self) -> None:
        """Stop the current reply or tool, and go on with the steering messages now.

        Like `cancel`, but the run goes on, unless this was the last turn that
        `max_turns` allows or the steering was taken back. It does nothing without
        steering that waits, or without a run. What a stopped tool did is not undone.
        """
        if self._running and self._steering:
            self._stop.interrupt()

    def steer(self, text: str) -> None:
        """Add a message before the next request, without interrupting anything.

        It waits until the model has replied and its tools are done. If the run ends
        first, or none is going, it stays in `waiting` and the next run takes it.
        """
        self._steering.append(text)

    def follow_up(self, text: str) -> None:
        """Go on with this message when the agent would otherwise stop.

        It counts as a new task, with `max_turns` turns of its own. It stays in
        `waiting` for the next run if this one ends without taking it: after a failure,
        a cancel, a reply that was cut off, or the last turn it may take.
        """
        self._follow_ups.append(text)

    @property
    def waiting(self) -> Waiting:
        """The messages that no run has taken yet."""
        return Waiting(
            steering=tuple(self._steering), follow_ups=tuple(self._follow_ups)
        )

    def take_waiting(self) -> Waiting:
        """Take back every waiting message, so that no run will use it."""
        waiting = self.waiting
        self._steering.clear()
        self._follow_ups.clear()
        return waiting

    def _take_next(self, ending: bool) -> Additions:
        """What the loop adds between two turns: all steering, or else one follow-up."""
        if self._steering:
            waiting = len(self._steering)
            texts = [self._take(self._steering) for _ in range(waiting)]
            return Additions([UserMessage(content=text) for text in texts])
        if ending and self._follow_ups:
            message = UserMessage(content=self._take(self._follow_ups))
            return Additions([message], restart_turn_count=True)
        return Additions()

    def send(self, command: Cancel | Steer | FollowUp | Interrupt) -> None:
        """Carry out a command that arrived as data.

        Prompt is not accepted here, because `run` has to hand back its events.
        """
        match command:
            case Cancel():
                self.cancel()
            case Steer():
                self.steer(command.text)
            case FollowUp():
                self.follow_up(command.text)
            case Interrupt():
                self.interrupt()
