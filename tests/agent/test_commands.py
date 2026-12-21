import pytest
from pydantic import TypeAdapter, ValidationError

from harness.agent.commands import AgentCommand, Cancel, Prompt

commands: TypeAdapter[AgentCommand] = TypeAdapter(AgentCommand)


def test_commands_survive_a_json_round_trip() -> None:
    for command in (Prompt(text="What does the README say?"), Cancel()):
        assert commands.validate_json(commands.dump_json(command)) == command


def test_a_command_is_known_by_its_type() -> None:
    assert commands.validate_json('{"type": "cancel"}') == Cancel()
    assert commands.validate_json('{"type": "prompt", "text": "Hi"}') == Prompt(
        text="Hi"
    )


@pytest.mark.parametrize(
    "text",
    [
        '{"type": "prompt", "text": ""}',
        '{"type": "pause"}',
        '{"type": "cancel", "now": true}',
    ],
)
def test_bad_commands_are_refused(text: str) -> None:
    with pytest.raises(ValidationError):
        commands.validate_json(text)
