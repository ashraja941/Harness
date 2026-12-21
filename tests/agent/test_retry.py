import pytest
from pydantic import ValidationError

from harness.agent.retry import RetryPolicy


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
