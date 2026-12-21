import pytest
from pydantic import ValidationError

from harness.agent.retry import RetryPolicy
from harness.coding.settings import Settings


def test_the_defaults_are_what_the_harness_used_before_settings() -> None:
    assert Settings() == Settings(
        model="gpt-6-luna",
        effort=None,
        max_turns=50,
        retry=RetryPolicy(max_retries=2, first_wait_seconds=1, longest_wait_seconds=30),
    )


def test_settings_survive_a_json_round_trip() -> None:
    settings = Settings(
        model="gpt-6.3-astra", effort="high", retry=RetryPolicy(max_retries=5)
    )

    assert Settings.model_validate_json(settings.model_dump_json()) == settings


@pytest.mark.parametrize(
    "values",
    [
        {"model": ""},
        {"effort": "extreme"},
        {"max_turns": 0},
        {"retry": {"max_retries": 50}},
        {"modle": "gpt-6-luna"},
    ],
)
def test_bad_values_are_refused(values: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate(values)


def test_the_schema_describes_every_setting() -> None:
    """A settings page builds its form from this, so nothing may be left blank."""
    schema = Settings.model_json_schema()
    retry_schema = schema["$defs"]["RetryPolicy"]

    for properties in (schema["properties"], retry_schema["properties"]):
        for name, field in properties.items():
            assert field.get("description"), f"{name} has no description"
    assert retry_schema["properties"]["max_retries"]["maximum"] == 10
