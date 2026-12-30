import pytest
from pydantic import TypeAdapter, ValidationError

from harness.agent.commands import (
    AgentCommand,
    Cancel,
    FollowUp,
    Interrupt,
    Prompt,
    Steer,
)

commands: TypeAdapter[AgentCommand] = TypeAdapter(AgentCommand)


def test_commands_survive_a_json_round_trip() -> None:
    for command in (
        Prompt(text="What does the README say?"),
        Cancel(),
        Steer(text="Check the tests too"),
        FollowUp(text="Then the docs"),
        Interrupt(),
    ):
        assert commands.validate_json(commands.dump_json(command)) == command


@pytest.mark.parametrize(
    "text",
    [
        '{"type": "prompt", "text": ""}',
        '{"type": "steer", "text": ""}',
        '{"type": "follow_up", "text": ""}',
        '{"type": "pause"}',
        '{"type": "cancel", "now": true}',
    ],
)
def test_bad_commands_are_refused(text: str) -> None:
    with pytest.raises(ValidationError):
        commands.validate_json(text)
