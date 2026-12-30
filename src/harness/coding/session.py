"""The coding agent for one folder, and everything an application needs to use it.

session = CodingSession.create(Path.cwd())
async for event in session.run("What does this project do?"):
    ...
"""

import os
from collections.abc import Sequence
from pathlib import Path
from typing import Self

from harness.agent.agent import Agent
from harness.agent.commands import Waiting
from harness.agent.run_events import RunEvents
from harness.agent.tools import Tool
from harness.ai.messages import Message
from harness.ai.provider import Provider
from harness.ai.providers.openai import OpenAIProvider
from harness.coding.settings import Settings, load_settings, user_settings_path
from harness.coding.tools.find import create_find_tool
from harness.coding.tools.read import create_read_tool
from harness.coding.tools.search import create_search_tool
from harness.coding.trace import TraceRecorder

SYSTEM = "You are a coding agent."
KEY_NAME = "OPENAI_API_KEY"


class MissingKeyError(Exception):
    """An API key is needed and there is none. The message says where to put it."""


class CodingSession:
    """One conversation with a coding agent that works in one folder.

    Most applications want `create`, which finds the settings and the API key. The
    constructor reads no files and no environment: it only uses what it is given.
    """

    def __init__(
        self,
        folder: Path,
        *,
        settings: Settings,
        provider: Provider,
        tools: Sequence[Tool] = (),
    ) -> None:
        """`tools` are added to the built-in ones, so their names must be different."""
        self._agent = Agent(
            provider=provider,
            model=settings.model,
            system=SYSTEM,
            tools=[
                create_read_tool(folder, settings.read),
                create_find_tool(folder),
                create_search_tool(folder),
                *tools,
            ],
            max_turns=settings.max_turns,
            effort=settings.effort,
            retry=settings.retry,
        )
        self._trace = TraceRecorder()

    @classmethod
    def create(
        cls,
        folder: Path,
        *,
        settings: Settings | None = None,
        provider: Provider | None = None,
        tools: Sequence[Tool] = (),
    ) -> Self:
        """Create a session, and find the parts that are left out.

        Without `settings`, the user's file is used, and unknown names in it are
        ignored. To show those, call `load_settings` and pass the result. Raises
        SettingsError if the file cannot be used.

        Without `provider`, it is OpenAI, with the key from the environment or from
        `.env` in the folder. Raises MissingKeyError or InvalidKeyError.
        """
        if settings is None:
            settings, _ = load_settings(user_settings_path())
        if provider is None:
            provider = OpenAIProvider(_find_key(folder))
        return cls(folder, settings=settings, provider=provider, tools=tools)

    @property
    def history(self) -> tuple[Message, ...]:
        """Every message so far."""
        return self._agent.history

    @property
    def trace(self) -> TraceRecorder:
        """Every event so far, with its time. The application decides if it is saved."""
        return self._trace

    def run(self, prompt: str) -> RunEvents:
        """Work on a prompt until the agent stops, reporting everything it does.

        Read the events to the end: the work only moves forward as they are read. Until
        they end or are closed, the session is busy and refuses another run.
        """
        return self._trace.watch(self._agent.run(prompt))

    def run_waiting(self) -> RunEvents | None:
        """Start a run with the oldest waiting message, or return None if there is none.

        A message can come too late for a run that is closing. To answer those too:

            events = session.run(prompt)
            while events is not None:
                async for event in events:
                    ...
                events = session.run_waiting()

        Steering goes before follow-ups. After a run that did not end as `done`, ask the
        user first, or use `take_waiting`. If the events are closed before the message
        is added, it waits again.
        """
        events = self._agent.run_waiting()
        return None if events is None else self._trace.watch(events)

    def steer(self, text: str) -> None:
        """Add a message before the next request, without interrupting anything.

        It waits until the model has replied and its tools are done. If the run ends
        first, or none is going, it stays in `waiting`.
        """
        self._agent.steer(text)

    def follow_up(self, text: str) -> None:
        """Go on with this message when the agent would otherwise stop.

        It counts as a new task, with a turn limit of its own. It stays in `waiting` if
        the run ends without taking it: after a failure, a cancel, a reply that was cut
        off, or the last turn it may take.
        """
        self._agent.follow_up(text)

    @property
    def waiting(self) -> Waiting:
        """The messages that no run has taken yet."""
        return self._agent.waiting

    def take_waiting(self) -> Waiting:
        """Take back every waiting message, so that no run will use it."""
        return self._agent.take_waiting()

    def cancel(self) -> None:
        """Stop the run that is going, if there is one.

        This returns at once. Keep reading the events: the run still closes everything
        it started, and ends with the reason `cancelled`, or `done` if the final answer
        was already complete.
        """
        self._agent.cancel()

    def interrupt(self) -> None:
        """Stop the current reply or tool, and go on with the steering messages now.

        Like `cancel`, but the run goes on, unless this was the last turn that
        `max_turns` allows or the steering was taken back. It does nothing without
        steering that waits, or without a run. What a stopped tool did is not undone.
        """
        self._agent.interrupt()


def _find_key(folder: Path) -> str:
    """The API key from the environment, or else from `.env` in the folder.

    The key from `.env` is not copied into the environment, because every program that
    a tool starts would get it too. An empty variable counts as set, on purpose: that
    switches the key in `.env` off.
    """
    key = os.environ.get(KEY_NAME)
    if key is None:
        key = _read_env_file(folder / ".env").get(KEY_NAME)
    if not key:
        raise MissingKeyError(
            f"Set {KEY_NAME}, or put it in a .env file in the project folder."
        )
    return key


def _read_env_file(path: Path) -> dict[str, str]:
    """The `NAME=value` lines of a .env file. The first one wins if a name is repeated.

    A line may start with `export`, so that a shell can load the file too. Blank lines,
    lines starting with # and lines without = are skipped.
    """
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    try:
        text = path.read_text(encoding="utf-8-sig")  # Windows programs add a marker.
    except (OSError, UnicodeDecodeError) as error:
        raise MissingKeyError(
            f"{path} cannot be read. Save it as UTF-8 text, or set {KEY_NAME}."
        ) from error
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip().removeprefix("export ").strip()
        values.setdefault(name, value.strip().strip("\"'"))
    return values
