"""A conversation written in advance, to see the whole flow without a real model."""

from harness.ai.messages import (
    AssistantBlock,
    AssistantMessage,
    ReasoningBlock,
    TextBlock,
    ToolCallBlock,
)
from harness.ai.providers.fake import FakeProvider

PROMPT = "What does the README say?"


def create_demo_provider() -> FakeProvider:
    """A fake model that reads README.md, then answers without having understood it."""
    return FakeProvider(
        [
            _reply(
                ReasoningBlock(text="I should read the file."),
                TextBlock(text="Let me look."),
                ToolCallBlock(
                    id="call_1", name="read", arguments={"path": "README.md"}
                ),
            ),
            _reply(TextBlock(text="This answer is scripted, so ask me again later.")),
        ]
    )


def _reply(*blocks: AssistantBlock) -> AssistantMessage:
    return AssistantMessage(provider="fake", model="scripted", content=blocks)
