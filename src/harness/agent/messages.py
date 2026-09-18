from typing import Literal, Any

from pydantic import Field

from harness.agent.tools import ToolCall
from harness.agent.types import WireModel


class UserMessage(WireModel):
    role: Literal["user"] = "user"
    content: str


class AssistantMessage(WireModel):
    role: Literal["assitant"] = "assitant"
    content: str
    tool_calls: list[ToolCall] = Field(default_factory=list)


# TODO: why is ok there
class ToolMessage(WireModel):
    role: Literal["tool"] = "tool"
    content: str
    tool_call_id: str
    name: str
    ok: bool = True


type AgentMessage = UserMessage | AssistantMessage | ToolMessage
