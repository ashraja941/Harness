"""How hard the loop tries again after a request fails.

The adapter says whether a retry could help, in ErrorInfo. This says how far the loop
may go. It is only data: the loop does the retrying.
"""

from typing import Self

from pydantic import ConfigDict, Field, model_validator

from harness.ai.base import DataModel


class RetryPolicy(DataModel):
    """How many times to try a failed request again, and how long to wait in between."""

    # The docstrings below become each field's description in the JSON schema, so a
    # settings page can show them.
    model_config = ConfigDict(use_attribute_docstrings=True)

    max_retries: int = Field(default=2, ge=0, le=10)
    """How many times to try a failed request again. 0 never retries."""

    first_wait_seconds: float = Field(default=1.0, gt=0, le=60)
    """Seconds to wait before the first retry. Each later wait is about twice as
    long."""

    longest_wait_seconds: float = Field(default=30.0, gt=0, le=300)
    """The longest wait between tries, in seconds. If the provider asks for a longer
    one, the request fails instead of waiting."""

    @model_validator(mode="after")
    def _check_longest_wait(self) -> Self:
        if self.longest_wait_seconds < self.first_wait_seconds:
            raise ValueError("longest_wait_seconds must be at least first_wait_seconds")
        return self
