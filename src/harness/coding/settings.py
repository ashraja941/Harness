"""Every choice a user can make, in one place.

The file, the flags and a future settings page all use this model, so they cannot
disagree. Each field has a default, limits and a description, and a settings page can
build its form from `Settings.model_json_schema()`.

The lower layers never read settings: `cli.py` hands them plain values. The API key is
never a setting. It stays in the environment, so a settings file is safe to share.
"""

from pydantic import ConfigDict, Field

from harness.agent.retry import RetryPolicy
from harness.ai.base import DataModel
from harness.ai.provider import Effort


class Settings(DataModel):
    """Every setting, with its default."""

    # The docstrings below become each field's description in the JSON schema.
    model_config = ConfigDict(use_attribute_docstrings=True)

    model: str = Field(default="gpt-6-luna", min_length=1)
    """The OpenAI model to use, such as gpt-6-luna or gpt-6.3-astra."""

    effort: Effort | None = None
    """How hard the model thinks. None uses the model's own default."""

    max_turns: int = Field(default=50, ge=1, le=1000)
    """The most turns in one run. Reaching it ends the run."""

    retry: RetryPolicy = Field(default_factory=RetryPolicy)
    """What to do when a request fails."""
