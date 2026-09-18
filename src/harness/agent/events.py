from harness.agent.messages import AgentMessage, AssistantMessage
from harness.agent.tools import AgentToolResult, ToolCall
from harness.agent.types import JSONValue, WireModel
from typing import Literal


class AgentStartEvent(WireModel):
    type: Literal["agent_start"] = "agent_start"


class AgentEndEvent(WireModel):
    type: Literal["agent_end"] = "agent_end"


class TurnStartEvent(WireModel):
    type: Literal["turn_start"] = "turn_start"
    turn: int


# TODO: why do we have turn in the end message also
class TurnEndEvent(WireModel):
    type: Literal["turn_end"] = "turn_end"
    turn: int


# TODO: Why do we have the message role here
class MessageStartEvent(WireModel):
    type: Literal["message_start"] = "message_start"
    message_role: Literal["assistant"] = "assistant"


class MessageDeltaEvent(WireModel):
    type: Literal["message_delta"] = "message_delta"
    delta: str


class MessageEndEvent(WireModel):
    type: Literal["message_end"] = "message_end"
    message: AssistantMessage


class ToolExecutionStartEvent(WireModel):
    type: Literal["tool_execution_start"] = "tool_execution_start"
    tool_call: ToolCall


# TODO: what does this even do?
class ToolExecutionUpdateEvent(WireModel):
    type: Literal["tool_execution_update"] = "tool_execution_update"
    tool_call_id: str
    message: str
    data: dict[str, JSONValue] | None = None


class ToolExecutionEndEvent(WireModel):
    type: Literal["tool_execution_end"] = "tool_execution_end"
    result: AgentToolResult


class ErrorEvent(WireModel):
    type: Literal["error"] = "error"
    message: str
    recoverable: bool = False
    data: dict[str, JSONValue] | None = None


type AgentEvent = (
    AgentStartEvent
    | AgentEndEvent
    | TurnStartEvent
    | TurnEndEvent
    | MessageStartEvent
    | MessageDeltaEvent
    | MessageEndEvent
    | ToolExecutionStartEvent
    | ToolExecutionUpdateEvent
    | ToolExecutionEndEvent
    | ErrorEvent
)
