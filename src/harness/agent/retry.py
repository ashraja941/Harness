"""How hard the loop tries again after a request fails.

The adapter says whether a retry could help, in ErrorInfo. RetryPolicy says how far the
loop may go, and retry_wait puts the two together. Neither sleeps nor sends anything:
the loop does the retrying.
"""

from typing import Self

from pydantic import ConfigDict, Field, model_validator

from harness.ai.base import DataModel
from harness.ai.errors import ErrorInfo

SMALLEST_JITTER = 0.75
LARGEST_JITTER = 1.25
"""The range of the random factor applied to a computed wait. Without it, runs that
failed together would all retry at the same moment and likely fail together again."""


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


DEFAULT_RETRY = RetryPolicy()
"""The policy used when none is given. Frozen, so it is safe to share."""


def retry_wait(
    policy: RetryPolicy, attempt: int, error: ErrorInfo, jitter: float
) -> float | None:
    """How long to wait before retry number `attempt`, or None to give up.

    `attempt` counts from 1. `jitter` is a random number from SMALLEST_JITTER to
    LARGEST_JITTER, passed in so that tests can choose it.
    """
    if not error.retryable or attempt > policy.max_retries:
        return None

    # The provider knows best when it will be ready, so its wait is used as it is.
    asked = error.retry_after_seconds
    if asked is not None:
        return asked if asked <= policy.longest_wait_seconds else None

    wait = policy.first_wait_seconds * 2.0 ** (attempt - 1) * jitter
    return min(wait, policy.longest_wait_seconds)
