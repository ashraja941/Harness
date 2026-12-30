"""Waiting for something, but not after the user has cancelled.

A cancel or an interrupt sets the flag of a StopSignal. The loop waits for its work and
the flag together, so it notices even while a model or a retry keeps it waiting.

Cancelling the asyncio task instead would be shorter, but the loop shares its task with
the frontend that reads the events. The cancel could then hit the frontend, and the
closing events would never arrive.
"""

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable

from harness.ai.base import DataModel


class StopSignal:
    """Tells the loop to stop: only the work of this turn, or the whole run."""

    def __init__(self) -> None:
        self.flag = asyncio.Event()
        """Set if the current work must stop, for either reason."""
        self.cancelled = False
        """True if the run must end too. It stays true, so a cancel always wins."""

    def cancel(self) -> None:
        self.cancelled = True
        self.flag.set()

    def interrupt(self) -> None:
        self.flag.set()

    def clear_interrupt(self) -> None:
        """Let the next turn work again, unless the run was cancelled."""
        if not self.cancelled:
            self.flag.clear()


async def wait_unless_cancelled[T](
    work: Awaitable[T], cancel: asyncio.Event
) -> T | None:
    """Return the result of the work, or stop it and return None if cancelled first.

    Raises RuntimeError if the work ends in a CancelledError that nobody here asked for.
    Passing that on would look like a cancel of the caller, and skip its closing events.
    """
    task = asyncio.ensure_future(work)
    flag = asyncio.ensure_future(cancel.wait())
    try:
        await asyncio.wait({task, flag}, return_when=asyncio.FIRST_COMPLETED)
        if task.cancelled():
            raise RuntimeError("It was cancelled from the inside")
        return task.result() if task.done() else None
    finally:
        flag.cancel()
        if not task.done():
            task.cancel()
            # Let it clean up, such as closing its connection, before going on.
            await asyncio.gather(task, return_exceptions=True)


async def until_cancelled[T: DataModel](
    items: AsyncIterator[T], cancel: asyncio.Event
) -> AsyncGenerator[T, None]:
    """Pass items on until they run out or the run is cancelled."""
    try:
        while not cancel.is_set():
            following: Awaitable[T | None] = anext(items, None)
            item = await wait_unless_cancelled(following, cancel)
            if item is None:
                return
            yield item
    finally:
        if isinstance(items, AsyncGenerator):
            closing: Awaitable[None] = items.aclose()
            await closing
