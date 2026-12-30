"""Traces: every event of a conversation, with when it happened, saved to a file.

Events already form a tree (run, turn, request, tool), so a list of them with times
shows what happened and where the time went. Each line of the file is one record:

    {"seconds": 0.0,   "event": {"type": "run_started"}}
    {"seconds": 0.001, "event": {"type": "message_added", "message": {...}}}
    {"seconds": 2.37,  "event": {"type": "tool_call_writing_started", ...}}

This only listens to events, so it works with every provider.
"""

import time
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from pathlib import Path

from harness.agent.events import AgentEvent, RunFinished
from harness.agent.run_events import RunEvents
from harness.ai.base import DataModel


class TraceRecord(DataModel):
    """One event, and when it happened."""

    seconds: float
    """Time since the trace started."""
    event: AgentEvent


class TraceRecorder:
    """Keeps every event of one conversation until it is written to a file.

    Records are kept in memory, so a trace can still be written at the end if
    something went wrong, even when nobody asked for one beforehand.
    """

    def __init__(self, clock: Callable[[], float] = time.perf_counter) -> None:
        self._clock = clock
        self._start = clock()
        self.records: list[TraceRecord] = []

    def watch(self, events: RunEvents) -> RunEvents:
        """Pass events on unchanged, recording each one as it goes by."""
        return RunEvents(self._record(events), if_unread=events.aclose)

    async def _record(self, events: RunEvents) -> AsyncGenerator[AgentEvent, None]:
        # If the reader stops early, end the run too, instead of leaving it open.
        async with aclosing(events):
            async for event in events:
                seconds = round(self._clock() - self._start, 6)
                self.records.append(TraceRecord(seconds=seconds, event=event))
                yield event

    @property
    def failed(self) -> bool:
        """True if any run in the conversation failed."""
        return any(
            isinstance(record.event, RunFinished) and record.event.reason == "failed"
            for record in self.records
        )

    def write(self, path: Path) -> None:
        """Save the trace as JSON Lines, one record per line."""
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [record.model_dump_json() + "\n" for record in self.records]
        path.write_text("".join(lines), encoding="utf-8")
