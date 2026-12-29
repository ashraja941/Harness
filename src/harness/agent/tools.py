"""Tools the agent can run, and how to create one."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import override

from pydantic import JsonValue, ValidationError
from pydantic.json_schema import GenerateJsonSchema

from harness.ai.base import DataModel
from harness.ai.json import find_problems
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
    arguments were written by a model, so they must be checked before they are used.
    `create_tool` takes care of that.
    """

    spec: ToolSpec
    run: Callable[[dict[str, JsonValue]], Awaitable[str]]


def create_tool[Arguments: DataModel](
    *,
    name: str,
    description: str,
    arguments: type[Arguments],
    run: Callable[[Arguments], Awaitable[str]],
) -> Tool:
    """Create a tool whose arguments are described by a class.

    The class is used twice: to tell the model what to send, and to check what it
    actually sent. `run` is only called with arguments that passed the check.
    """

    async def check_then_run(raw_arguments: dict[str, JsonValue]) -> str:
        try:
            checked = arguments.model_validate(raw_arguments)
        except ValidationError as error:
            raise ToolError(_explain(error)) from error
        return await run(checked)

    parameters: dict[str, JsonValue] = arguments.model_json_schema(
        schema_generator=_SchemaWithoutTitles
    )
    parameters.pop("title")
    spec = ToolSpec(name=name, description=description, parameters=parameters)
    return Tool(spec=spec, run=check_then_run)


def _explain(error: ValidationError) -> str:
    """Say what is wrong with each argument, in words a model can act on."""
    problems = [f"{p.name}: {p.message}" for p in find_problems(error)]
    return "Invalid arguments. " + "; ".join(problems)


class _SchemaWithoutTitles(GenerateJsonSchema):
    """Leaves out titles such as "Path" for `path`. The model pays for every word."""

    @override
    def field_title_should_be_set(self, schema: object) -> bool:
        return False
