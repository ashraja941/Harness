"""The events of one run, as `Agent.run` and `CodingSession.run` return them."""

import inspect
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from typing import override

from harness.agent.events import AgentEvent


class RunEvents(AsyncIterator[AgentEvent]):
    """Read them to the end with `async for`, or use `aclose` to stop early.

    A generator alone is not enough. Python never enters one that is closed before its
    first event is read, so its `finally` does not run. `if_unread` is called then.
    """

    def __init__(
        self,
        events: AsyncGenerator[AgentEvent, None],
        *,
        if_unread: Callable[[], Awaitable[None]],
    ) -> None:
        self._events = events
        self._if_unread = if_unread

    @override
    async def __anext__(self) -> AgentEvent:
        return await anext(self._events)

    async def aclose(self) -> None:
        """End the run at once, without its closing events. Closing twice is fine."""
        unread = inspect.getasyncgenstate(self._events) == inspect.AGEN_CREATED
        closing: Awaitable[None] = self._events.aclose()
        await closing
        if unread:
            await self._if_unread()
