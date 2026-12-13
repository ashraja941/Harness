"""How a tool is described to a model."""

from pydantic import JsonValue

from harness.ai.base import DataModel


class ToolSpec(DataModel):
    """Everything the model is told about a tool.

    The model chooses tools using only this, so `description` is really part of the
    prompt. The code that runs the tool lives in the agent layer, out of its sight.
    """

    name: str
    description: str
    parameters: dict[str, JsonValue]
    """JSON Schema for the arguments, e.g. {"type": "object", "properties": ...}."""
