"""Every choice a user can make, in one place.

The file, the flags and a future settings page all use this model, so they cannot
disagree. Each field has a default, limits and a description, and a settings page can
build its form from `Settings.model_json_schema()`.

The lower layers never read settings: `cli.py` hands them plain values. The API key is
never a setting. It stays in the environment, so a settings file is safe to share.
"""

import json
from collections.abc import Mapping
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic_core import ErrorDetails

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


class SettingsError(Exception):
    """The settings file cannot be used. The message says where and why."""


def user_settings_path() -> Path:
    """Where the user's settings live: `~/.harness/settings.json`."""
    return Path.home() / ".harness" / "settings.json"


def load_settings(path: Path) -> tuple[Settings, list[str]]:
    """Read settings from a file, and say which of its keys were not understood.

    A missing file means every default. Unknown keys, such as a typo or a setting from
    a newer version, are left out and named in the returned warnings, so the harness
    still starts. Anything else wrong with the file raises SettingsError: it never
    falls back to the defaults without saying so.
    """
    if not path.exists():
        return Settings(), []

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as error:
        raise SettingsError(f"{path}: cannot be read. {error}") from error
    except json.JSONDecodeError as error:
        raise SettingsError(
            f"{path}: not valid JSON, at line {error.lineno} column {error.colno}: "
            f"{error.msg}"
        ) from error
    if not isinstance(data, dict):
        raise SettingsError(f"{path}: must hold a JSON object, such as {{}}")

    unknown: list[str] = []
    known = _drop_unknown(data, Settings, "", unknown)
    try:
        settings = Settings.model_validate(known)
    except ValidationError as error:
        problems = "\n".join(_describe(problem) for problem in error.errors())
        raise SettingsError(f"{path}:\n{problems}") from error

    warnings = [f'{path}: unknown setting "{name}", ignored' for name in unknown]
    return settings, warnings


def apply_overrides(settings: Settings, overrides: Mapping[str, object]) -> Settings:
    """Replace some settings, such as from flags, checking them like the file.

    A value of None means it was not given, so the setting keeps its value.
    """
    given = {name: value for name, value in overrides.items() if value is not None}
    try:
        return Settings.model_validate(settings.model_dump() | given)
    except ValidationError as error:
        problems = "\n".join(_describe(problem) for problem in error.errors())
        raise SettingsError(f"Bad option:\n{problems}") from error


def _drop_unknown(
    data: dict[str, object], model: type[BaseModel], prefix: str, unknown: list[str]
) -> dict[str, object]:
    """Copy `data` without the keys `model` does not have, noting each one dropped.

    Nested settings, such as `retry`, are checked the same way.
    """
    known: dict[str, object] = {}
    for key, value in data.items():
        field = model.model_fields.get(key)
        if field is None:
            unknown.append(prefix + key)
            continue
        inner = field.annotation
        if isinstance(inner, type) and issubclass(inner, BaseModel):
            if isinstance(value, dict):
                value = _drop_unknown(value, inner, f"{prefix}{key}.", unknown)
        known[key] = value
    return known


def _describe(problem: ErrorDetails) -> str:
    """One line for one bad value: the setting, what is wrong, and the value given."""
    name = ".".join(str(part) for part in problem["loc"])
    return f"  {name}: {problem['msg']}, not {json.dumps(problem['input'])}"
