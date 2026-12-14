import pytest
from pydantic import Field, JsonValue

from harness.agent.tools import ToolError, create_tool
from harness.ai.base import DataModel


class GreetArguments(DataModel):
    name: str = Field(description="Who to greet")
    times: int = 1


async def greet(arguments: GreetArguments) -> str:
    return " ".join([f"Hello {arguments.name}."] * arguments.times)


GREET = create_tool(
    name="greet", description="Greet someone.", arguments=GreetArguments, run=greet
)


def test_model_is_told_about_the_arguments() -> None:
    assert GREET.spec.name == "greet"
    assert GREET.spec.description == "Greet someone."
    assert GREET.spec.parameters == {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Who to greet"},
            "times": {"type": "integer", "default": 1},
        },
        "required": ["name"],
        "additionalProperties": False,
    }


async def test_runs_with_checked_arguments() -> None:
    assert await GREET.run({"name": "Ada", "times": 2}) == "Hello Ada. Hello Ada."


@pytest.mark.parametrize(
    ("arguments", "explanation"),
    [
        ({}, "name: Field required"),
        ({"name": 5}, "name: Input should be a valid string"),
        ({"name": "Ada", "tone": "warm"}, "tone: Extra inputs are not permitted"),
    ],
)
async def test_wrong_arguments_are_explained(
    arguments: dict[str, JsonValue], explanation: str
) -> None:
    with pytest.raises(ToolError) as error:
        await GREET.run(arguments)

    assert str(error.value) == f"Invalid arguments. {explanation}"
