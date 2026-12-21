import pytest
from pydantic import ValidationError

from harness.agent.retry import (
    LARGEST_JITTER,
    SMALLEST_JITTER,
    RetryPolicy,
    retry_wait,
)
from harness.ai.errors import ErrorInfo


def test_the_defaults_follow_the_plan() -> None:
    policy = RetryPolicy()

    assert policy.max_retries == 2
    assert policy.first_wait_seconds == 1
    assert policy.longest_wait_seconds == 30


@pytest.mark.parametrize(
    "values",
    [
        {"max_retries": -1},
        {"max_retries": 11},
        {"first_wait_seconds": 0},
        {"longest_wait_seconds": 301},
    ],
)
def test_values_outside_the_limits_are_refused(values: dict[str, float]) -> None:
    with pytest.raises(ValidationError):
        RetryPolicy.model_validate(values)


def test_the_longest_wait_cannot_be_shorter_than_the_first() -> None:
    with pytest.raises(ValidationError, match="at least first_wait_seconds"):
        RetryPolicy(first_wait_seconds=10, longest_wait_seconds=5)


def test_zero_retries_is_allowed() -> None:
    assert RetryPolicy(max_retries=0).max_retries == 0


def failure(retryable: bool = True, retry_after: float | None = None) -> ErrorInfo:
    return ErrorInfo(
        kind="rate_limit",
        message="Slow down",
        retryable=retryable,
        retry_after_seconds=retry_after,
    )


def waits(
    policy: RetryPolicy, error: ErrorInfo, jitter: float = 1
) -> list[float | None]:
    """The answer for each attempt, from 1 to one past the limit."""
    return [
        retry_wait(policy, attempt, error, jitter)
        for attempt in range(1, policy.max_retries + 2)
    ]


def test_waits_double_until_the_retries_run_out() -> None:
    policy = RetryPolicy(max_retries=4)

    assert waits(policy, failure()) == [1, 2, 4, 8, None]


def test_no_wait_is_longer_than_the_longest() -> None:
    policy = RetryPolicy(max_retries=4, longest_wait_seconds=3)

    assert waits(policy, failure()) == [1, 2, 3, 3, None]


def test_zero_retries_gives_up_at_once() -> None:
    assert waits(RetryPolicy(max_retries=0), failure()) == [None]


def test_an_error_that_cannot_be_retried_gives_up_at_once() -> None:
    assert retry_wait(RetryPolicy(), 1, failure(retryable=False), 1) is None


def test_jitter_moves_the_wait_both_ways_but_never_past_the_cap() -> None:
    policy = RetryPolicy(max_retries=6, first_wait_seconds=2, longest_wait_seconds=10)

    assert retry_wait(policy, 1, failure(), SMALLEST_JITTER) == 1.5
    assert retry_wait(policy, 1, failure(), LARGEST_JITTER) == 2.5
    assert retry_wait(policy, 3, failure(), LARGEST_JITTER) == 10


def test_the_providers_wait_is_used_as_it_is() -> None:
    assert retry_wait(RetryPolicy(), 1, failure(retry_after=5), LARGEST_JITTER) == 5


def test_a_providers_wait_longer_than_the_longest_gives_up() -> None:
    policy = RetryPolicy(longest_wait_seconds=30)

    assert retry_wait(policy, 1, failure(retry_after=120), 1) is None


def test_the_providers_wait_still_counts_as_a_retry() -> None:
    policy = RetryPolicy(max_retries=1)

    assert waits(policy, failure(retry_after=5)) == [5, None]
