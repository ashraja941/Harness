import pytest
from pydantic import TypeAdapter, ValidationError

from harness.ai.messages import (
    AssistantMessage,
    Message,
    ReasoningBlock,
    TextBlock,
    ToolCallBlock,
    ToolResultMessage,
    UserMessage,
)

READ_CALL = ToolCallBlock(id="call_1", name="read", arguments={"path": "README.md"})
REASONING = ReasoningBlock(
    text="I should read it.", provider_data={"encrypted": "abc", "parts": []}
)


def test_conversation_survives_json_round_trip() -> None:
    adapter: TypeAdapter[list[Message]] = TypeAdapter(list[Message])
    conversation: list[Message] = [
        UserMessage(content="What does the README say?"),
        AssistantMessage(
            provider="fake",
            model="fake",
            content=(REASONING, TextBlock(text="Let me look."), READ_CALL),
        ),
        ToolResultMessage(tool_call_id="call_1", content="# Harness"),
        AssistantMessage(
            provider="fake",
            model="fake",
            content=(TextBlock(text="It describes Harness."),),
        ),
    ]

    restored = adapter.validate_json(adapter.dump_json(conversation))

    assert restored == conversation


def test_assistant_message_separates_its_blocks() -> None:
    message = AssistantMessage(
        provider="fake",
        model="fake",
        content=(
            REASONING,
            TextBlock(text="Let me "),
            READ_CALL,
            TextBlock(text="look."),
        ),
    )

    assert message.text == "Let me look."
    assert message.tool_calls == (READ_CALL,)


def test_unknown_fields_are_rejected() -> None:
    with pytest.raises(ValidationError):
        UserMessage.model_validate({"content": "hi", "contnet": "typo"})


def test_messages_cannot_be_changed() -> None:
    message = UserMessage(content="hi")

    with pytest.raises(ValidationError):
        message.content = "changed"  # type: ignore[misc]  # what we test
