"""What a frontend can ask the agent to do. Events go up; commands come down.

Like events, commands are plain data that survive a JSON round trip, so they can
be sent from another process.
"""

from typing import Annotated, Literal

from pydantic import Field

from harness.ai.base import DataModel


class Prompt(DataModel):
    """Start a run: work on this text until done."""

    type: Literal["prompt"] = "prompt"
    text: str = Field(min_length=1)


class Cancel(DataModel):
    """Stop the run that is going. Everything it started still finishes, and the run
    ends with the reason `cancelled`, or `done` if the final answer was already
    complete."""

    type: Literal["cancel"] = "cancel"


class Steer(DataModel):
    """Add this text before the next request, without interrupting anything."""

    type: Literal["steer"] = "steer"
    text: str = Field(min_length=1)


class FollowUp(DataModel):
    """Go on with this text when the agent would otherwise stop."""

    type: Literal["follow_up"] = "follow_up"
    text: str = Field(min_length=1)


class Interrupt(DataModel):
    """Stop the current reply or tool, and go on with the steering messages now."""

    type: Literal["interrupt"] = "interrupt"


type AgentCommand = Annotated[
    Prompt | Cancel | Steer | FollowUp | Interrupt, Field(discriminator="type")
]


class Waiting(DataModel):
    """The messages that the agent has not taken yet, oldest first."""

    steering: tuple[str, ...] = ()
    follow_ups: tuple[str, ...] = ()
