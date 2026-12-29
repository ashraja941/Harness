"""The agent: remembers the conversation and starts runs."""

import asyncio
from collections.abc import AsyncGenerator, Sequence
from contextlib import aclosing

from harness.agent.commands import Cancel
from harness.agent.events import AgentEvent, MessageAdded
from harness.agent.loop import run_loop
from harness.agent.retry import DEFAULT_RETRY, RetryPolicy
from harness.agent.tools import Tool
from harness.ai.messages import Message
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
        self._cancel = asyncio.Event()

    @property
    def history(self) -> tuple[Message, ...]:
        """Every message so far. It only grows, through MessageAdded events."""
        return tuple(self._history)

    def run(self, prompt: str) -> AsyncGenerator[AgentEvent, None]:
        """Work on a prompt until the agent stops, reporting everything it does.

        Read the events to the end: the work only moves forward as they are read. Until
        they end, the agent is busy and refuses another run, even if none was read.
        """
        if self._running:
            raise RuntimeError("The agent is already working on a prompt")

        # Not in `_work`, which only begins when the first event is read. `cancel` has
        # to work before that.
        self._running = True
        self._cancel = asyncio.Event()  # A new flag, so an old cancel cannot stop it.
        return self._work(prompt)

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
                cancel=self._cancel,
            )
            async with aclosing(events):
                async for event in events:
                    # Before passing it on, so the history is never behind the frontend.
                    if isinstance(event, MessageAdded):
                        self._history.append(event.message)
                    yield event
        finally:
            self._running = False

    def cancel(self) -> None:
        """Stop the run that is going, if there is one.

        This returns at once. Keep reading the events: the run still closes everything
        it started, and ends with the reason `cancelled`.
        """
        if self._running:
            self._cancel.set()

    def send(self, command: Cancel) -> None:
        """Carry out a command that arrived as data.

        Prompt is not accepted here, because `run` has to hand back its events.
        """
        self.cancel()
