import json
from pathlib import Path

from keyboard import press
from textual.app import App
from textual.widgets import Input, Select, Static

from harness.coding.settings import Settings
from harness.frontends.settings_page import SettingsPage, read_fields


class PageApp(App[None]):
    """Only the settings page, and what it closed with."""

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path
        self.saved: bool | None = None

    def on_mount(self) -> None:
        self.push_screen(SettingsPage(self.path), self.close)

    def close(self, saved: bool | None) -> None:
        self.saved = saved


def test_every_setting_becomes_a_field() -> None:
    fields = {field.name: field for field in read_fields(Settings.model_json_schema())}

    assert list(fields) == [
        "model",
        "effort",
        "max_turns",
        "retry.max_retries",
        "retry.first_wait_seconds",
        "retry.longest_wait_seconds",
        "read.line_numbers",
        "read.show_total",
    ]
    assert fields["read.show_total"].choices == ("on", "off")
    assert fields["read.show_total"].default == "default: on"
    assert fields["effort"].choices == ("low", "medium", "high")
    assert fields["effort"].description.startswith("How hard the model thinks.")
    assert fields["max_turns"].default == "default: 50"
    assert fields["max_turns"].description.endswith("(at least 1, at most 1000)")


async def test_only_changes_are_saved(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text('{"max_turns": 7, "colour": "blue"}')
    app = PageApp(path)
    async with app.run_test(size=(100, 60)) as pilot:
        await pilot.pause()
        model, turns, retries, *_ = app.screen.query(Input)
        assert (model.value, turns.value) == ("", "7")
        turns.value = ""
        retries.value = "5"
        app.screen.query(Select)[0].value = "high"
        await press(pilot, "ctrl+s")
        await pilot.pause()

    assert app.saved
    assert json.loads(path.read_text()) == {
        "colour": "blue",
        "effort": "high",
        "retry": {"max_retries": 5},
    }


async def test_on_and_off_are_saved_as_true_and_false(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text('{"read": {"line_numbers": true}}')
    app = PageApp(path)
    async with app.run_test(size=(100, 60)) as pilot:
        await pilot.pause()
        _, numbers, total = app.screen.query(Select)
        assert (numbers.value, total.value) == ("on", Select.NULL)
        numbers.value = Select.NULL
        total.value = "off"
        await press(pilot, "ctrl+s")
        await pilot.pause()

    assert json.loads(path.read_text()) == {"read": {"show_total": False}}


async def test_bad_values_are_explained_and_not_saved(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    app = PageApp(path)
    async with app.run_test(size=(100, 60)) as pilot:
        await pilot.pause()
        app.screen.query(Input)[1].value = "0"
        await press(pilot, "ctrl+s")
        await pilot.pause()
        [problem] = [line for line in app.screen.query(".problem") if line.display]
        assert isinstance(problem, Static)
        assert "greater than or equal to 1" in str(problem.content)

        # A problem between two fields belongs to neither, so it goes at the bottom.
        app.screen.query(Input)[1].value = ""
        app.screen.query(Input)[3].value = "50"
        await press(pilot, "ctrl+s")
        await pilot.pause()
        [problem] = [line for line in app.screen.query(".problem") if line.display]
        assert isinstance(problem, Static)
        assert "longest_wait_seconds must be at least" in str(problem.content)

    assert app.saved is None
    assert not path.exists()


async def test_the_name_of_the_focused_setting_is_visible(tmp_path: Path) -> None:
    app = PageApp(tmp_path / "settings.json")
    async with app.run_test(size=(100, 24)) as pilot:
        await pilot.pause()
        names = app.screen.query(".name")
        assert len(names) == 8
        for name in names:
            await pilot.pause()
            assert app.screen.query_one("#fields").region.contains_region(name.region)
            await press(pilot, "tab")
