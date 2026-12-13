"""A tool the agent can run."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from pydantic import JsonValue

from harness.ai.tools import ToolSpec


class ToolError(Exception):
    """Raised by a tool when it could not do what the model asked.

    The message is sent to the model, so it should say what went wrong and, if
    possible, what to try instead.
    """


@dataclass(frozen=True)
class Tool:
    """A tool's description for the model, plus the function that does the work.

    `run` takes the model's arguments and returns the text the model will see. The
    arguments were written by a model, so `run` must check them before using them.
    """

    spec: ToolSpec
    run: Callable[[dict[str, JsonValue]], Awaitable[str]]
