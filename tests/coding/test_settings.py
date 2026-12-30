import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from harness.agent.retry import RetryPolicy
from harness.coding.settings import (
    Settings,
    SettingsError,
    apply_overrides,
    load_settings,
    save_settings,
    user_settings_path,
)


def test_the_defaults_are_what_the_harness_used_before_settings() -> None:
    assert Settings() == Settings(
        model="gpt-6-luna",
        effort=None,
        max_turns=50,
        retry=RetryPolicy(max_retries=2, first_wait_seconds=1, longest_wait_seconds=30),
    )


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
    groups = [group for group in schema["$defs"].values() if "properties" in group]

    assert len(groups) == 2  # retry and read
    for group in (schema, *groups):
        for name, field in group["properties"].items():
            assert field.get("description"), f"{name} has no description"
    retry_schema = schema["$defs"]["RetryPolicy"]
    assert retry_schema["properties"]["max_retries"]["maximum"] == 10


def write(folder: Path, text: str) -> Path:
    path = folder / "settings.json"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_missing_file_means_every_default(tmp_path: Path) -> None:
    assert load_settings(tmp_path / "settings.json") == (Settings(), [])


def test_the_file_changes_only_the_settings_it_names(tmp_path: Path) -> None:
    path = write(tmp_path, '{"model": "gpt-6.3-astra", "retry": {"max_retries": 5}}')

    settings, warnings = load_settings(path)

    assert settings == Settings(model="gpt-6.3-astra", retry=RetryPolicy(max_retries=5))
    assert warnings == []


def test_a_file_from_a_windows_program_can_be_read(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text('{"max_turns": 5}', encoding="utf-8-sig")

    assert load_settings(path) == (Settings(max_turns=5), [])


def test_unknown_settings_are_ignored_with_a_warning(tmp_path: Path) -> None:
    path = write(
        tmp_path, '{"modle": "x", "max_turns": 5, "retry": {"max_retires": 9}}'
    )

    settings, warnings = load_settings(path)

    assert settings == Settings(max_turns=5)
    assert warnings == [
        f'{path}: unknown setting "modle", ignored',
        f'{path}: unknown setting "retry.max_retires", ignored',
    ]


def test_a_bad_value_names_the_file_the_setting_and_the_value(
    tmp_path: Path,
) -> None:
    path = write(tmp_path, '{"retry": {"max_retries": 50}}')

    with pytest.raises(SettingsError) as error:
        load_settings(path)

    assert str(error.value) == (
        f"{path}:\n"
        "  retry.max_retries: Input should be less than or equal to 10, not 50"
    )


def test_every_bad_value_is_listed(tmp_path: Path) -> None:
    path = write(tmp_path, '{"max_turns": 0, "effort": "extreme"}')

    with pytest.raises(SettingsError) as error:
        load_settings(path)

    lines = str(error.value).splitlines()
    assert lines[0] == f"{path}:"
    assert [line.split(":")[0].strip() for line in lines[1:]] == [
        "effort",
        "max_turns",
    ]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"model": ', "not valid JSON, at line 1 column 11"),
        ("[]", "must hold a JSON object"),
    ],
)
def test_a_broken_file_is_refused(tmp_path: Path, text: str, expected: str) -> None:
    with pytest.raises(SettingsError, match=expected):
        load_settings(write(tmp_path, text))


def test_the_user_file_is_in_the_home_folder(home: Path) -> None:
    assert user_settings_path() == home / ".harness" / "settings.json"


def test_overrides_replace_only_the_values_given() -> None:
    settings = Settings(model="gpt-6.3-astra", effort="high", max_turns=5)

    changed = apply_overrides(settings, {"model": "gpt-6-luna", "effort": None})

    assert changed == Settings(model="gpt-6-luna", effort="high", max_turns=5)


def test_a_bad_override_is_refused_like_a_bad_file() -> None:
    with pytest.raises(SettingsError) as error:
        apply_overrides(Settings(), {"model": ""})

    assert str(error.value) == (
        'Bad option:\n  model: String should have at least 1 character, not ""'
    )


def test_saved_settings_load_again(tmp_path: Path) -> None:
    path = tmp_path / "new folder" / "settings.json"

    save_settings(path, {"model": "gpt-6.3-astra", "retry.max_retries": "5"})

    settings, warnings = load_settings(path)
    assert settings == Settings(model="gpt-6.3-astra", retry=RetryPolicy(max_retries=5))
    assert warnings == []
    assert list(path.parent.iterdir()) == [path]  # no temporary file is left


def test_saving_leaves_the_rest_of_the_file_alone(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text(
        '{"colour": "blue", "max_turns": 7, "retry": {"max_retries": 5, "new": 1}}'
    )

    save_settings(path, {"max_turns": None, "retry.max_retries": None})

    assert json.loads(path.read_text()) == {"colour": "blue", "retry": {"new": 1}}


def test_bad_values_are_named_and_change_nothing(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text('{"max_turns": 7}')

    with pytest.raises(SettingsError) as caught:
        save_settings(path, {"model": "gpt-6.3-astra", "retry.max_retries": "50"})

    assert list(caught.value.problems) == ["retry.max_retries"]
    assert path.read_text() == '{"max_turns": 7}'


def test_a_link_to_the_settings_file_stays_a_link(tmp_path: Path) -> None:
    real = write(tmp_path, "{}")
    link = tmp_path / "link.json"
    try:
        link.symlink_to(real)
    except OSError:
        pytest.skip("Normal Windows users may not create links to files")

    save_settings(link, {"max_turns": 5})

    assert link.is_symlink()
    assert load_settings(real)[0].max_turns == 5
