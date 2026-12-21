"""What a frontend can ask the agent to do. Events go up; commands come down.

Like events, commands are plain data that survive a JSON round trip, so a frontend
could one day send them from another process.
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
    ends with the reason `cancelled`."""

    type: Literal["cancel"] = "cancel"


type AgentCommand = Annotated[Prompt | Cancel, Field(discriminator="type")]
