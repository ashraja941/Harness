"""The user's settings, and the file they are saved in.

The file, the flags and the settings page are all checked by this model. Each field has
a default, limits and a description, and a settings page can build its form from
`Settings.model_json_schema()`.

The lower layers never read settings: they are handed plain values. The API key is
never a setting. It stays in the environment or in `.env`, so a settings file is safe to
share.
"""

import json
import os
from collections.abc import Mapping
from pathlib import Path

from pydantic import ConfigDict, Field, ValidationError

from harness.agent.retry import RetryPolicy
from harness.ai.base import DataModel
from harness.ai.json import Problem, find_problems, parse_json
from harness.ai.provider import Effort
from harness.coding.tools.read import ReadOptions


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

    read: ReadOptions = Field(default_factory=ReadOptions)
    """What the `read` tool returns."""


class SettingsError(Exception):
    """The settings cannot be used or saved. The message says where and why."""

    def __init__(self, message: str, problems: Mapping[str, str] | None = None) -> None:
        super().__init__(message)
        self.problems = dict(problems or {})
        """What is wrong with each bad setting, by name, such as `retry.max_retries`."""


def user_settings_path() -> Path:
    return Path.home() / ".harness" / "settings.json"


def load_settings(path: Path) -> tuple[Settings, list[str]]:
    """Read settings from a file, and say which of its keys were not understood.

    A missing file means every default. Unknown keys, such as a typo or a setting from
    a newer version, are left out and named in the returned warnings, so the harness
    still starts. Anything else wrong with the file raises SettingsError: it never
    falls back to the defaults without saying so.
    """
    settings, unknown = _check(path, _read_object(path))
    return settings, [f'{path}: unknown setting "{name}", ignored' for name in unknown]


def save_settings(path: Path, changes: Mapping[str, object]) -> None:
    """Change some settings in the file and leave the rest of it alone.

    Names have dots for nested settings, such as `retry.max_retries`. A value of None
    removes the setting, so its default is used, now and if the default ever changes.
    Unknown keys stay in the file: a newer version may need them.

    Raises SettingsError, and changes nothing, if the result would not be valid.
    """
    data = _read_object(path)
    for name, value in changes.items():
        _set_value(data, name, value)
    settings, _ = _check(path, data)

    # Save the checked values, so that "5" from a form is saved as the number 5.
    checked: dict[str, object] = settings.model_dump(mode="json")
    for name, value in changes.items():
        if value is not None:
            _set_value(data, name, get_value(checked, name))

    # Write another file and then swap them, so a crash cannot leave half a file. If the
    # path is a link, resolve() gives the file it leads to, so the link stays a link.
    path = path.resolve()
    temporary = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    except OSError as error:
        raise SettingsError(f"{path}: cannot be saved. {error}") from error


def get_value(data: Mapping[str, object], name: str) -> object:
    """Look up a dotted name in nested settings. None if it is not there."""
    value: object = data
    for part in name.split("."):
        value = value.get(part) if isinstance(value, Mapping) else None
    return value


def apply_overrides(settings: Settings, overrides: Mapping[str, object]) -> Settings:
    """Replace some settings, such as from flags. Raises SettingsError for a bad value.

    A value of None means it was not given, so the setting keeps its value. Unlike in
    the file, an unknown name is an error. Names with dots do not work here.
    """
    values: dict[str, object] = settings.model_dump()
    values |= {name: value for name, value in overrides.items() if value is not None}
    try:
        return Settings.model_validate(values)
    except ValidationError as error:
        problems = "\n".join(_describe(problem) for problem in find_problems(error))
        raise SettingsError(f"Bad option:\n{problems}") from error


def _read_object(path: Path) -> dict[str, object]:
    """Read the file as a JSON object, without checking what is in it."""
    if not path.exists():
        return {}
    try:
        data = parse_json(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError) as error:
        raise SettingsError(f"{path}: cannot be read. {error}") from error
    except json.JSONDecodeError as error:
        raise SettingsError(
            f"{path}: not valid JSON, at line {error.lineno} column {error.colno}: "
            f"{error.msg}"
        ) from error
    if not isinstance(data, dict):
        raise SettingsError(f"{path}: must hold a JSON object, such as {{}}")
    return dict(data)


def _check(path: Path, data: Mapping[str, object]) -> tuple[Settings, list[str]]:
    """Turn the file's contents into settings, and list the keys we do not know."""
    unknown: list[str] = []
    known = _drop_unknown(data, Settings, "", unknown)
    try:
        return Settings.model_validate(known), unknown
    except ValidationError as error:
        lines = "\n".join(_describe(problem) for problem in find_problems(error))
        messages = {problem.name: problem.message for problem in find_problems(error)}
        raise SettingsError(f"{path}:\n{lines}", messages) from error


def _set_value(data: dict[str, object], name: str, value: object) -> None:
    """Set a dotted name in nested settings, or remove it if the value is None."""
    first, _, rest = name.partition(".")
    if rest:
        inner = data.get(first)
        inner = inner if isinstance(inner, dict) else {}
        _set_value(inner, rest, value)
        value = inner or None  # Do not leave an empty group behind.
    if value is None:
        data.pop(first, None)
    else:
        data[first] = value


def _drop_unknown(
    data: Mapping[str, object], model: type[DataModel], prefix: str, unknown: list[str]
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
        inner: object = field.annotation
        # mypy counts `type` itself as Any.
        if isinstance(inner, type) and issubclass(inner, DataModel):  # type: ignore[misc]
            if isinstance(value, dict):
                value = _drop_unknown(value, inner, f"{prefix}{key}.", unknown)
        known[key] = value
    return known


def _describe(problem: Problem) -> str:
    """One line for one bad value: the setting, what is wrong, and the value given."""
    return f"  {problem.name}: {problem.message}, not {json.dumps(problem.value)}"
