from collections.abc import Mapping

from pydantic import Field

from harness.agent.types import JSONValue, WireModel

ToolExecutor = Callable[[Mapping[str, JSONValue]], Awaitable["AgentToolResult"]]


class ToolCall(WireModel):
    """Request from the assistant to execute a tool call"""

    id: str
    name: str
    arguments: dict[str, JSONValue] = Field(default_factory=dict)


# TODO: what is ok doing there
class AgentToolResult(WireModel):
    """The result from the tool call"""

    tool_call_id: str
    name: str
    ok: bool
    content: str
    data: dict[str, JSONValue] | None = None
    error: str | None = None


# TODO: why use mapping instead of dict here (I think it's the way we parse JSON but idk)
class AgentTool:
    name: str
    description: str
    input_schema: Mapping[str, JSONValue]
    tool_executor: ToolExecutor

    async def execute(self, arguements: Mapping[str, JSONValue]) -> AgentToolResult:
        return await self.tool_executor(arguements)
