"""The settings page: a form for `settings.json`.

The form is built from the JSON schema of `Settings`, so a new setting appears here by
itself, with its description and limits. Checking and saving is done by `coding`.

An empty field means the default. Only settings that were chosen are in the file.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, override

from pydantic import BaseModel, JsonValue
from pydantic import Field as ModelField
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widget import Widget
from textual.widgets import Button, Input, Select, Static

from harness.coding.settings import (
    Settings,
    SettingsError,
    get_value,
    load_settings,
    save_settings,
)


@dataclass(frozen=True)
class Field:
    """One setting, as the form shows it."""

    name: str
    """With dots for nested settings, such as `retry.max_retries`."""
    description: str
    default: str
    choices: tuple[str, ...] = ()


class SettingsPage(ModalScreen[bool]):
    """Edits the settings file. Closes with True if something was saved."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "close", "Close"),
        Binding("ctrl+s", "save", "Save"),
        # The keys of the app do not work here. The first one copies selected text, and
        # passes the key on if there is none.
        Binding("ctrl+c", "screen.copy_text", "Copy", show=False),
        Binding("ctrl+c", "app.stop_or_leave", "Stop, twice to quit", show=False),
    ]
    CSS = """
    SettingsPage { align: center middle; }
    #form { width: 80; max-width: 95%; height: 90%; padding: 1 2;
            background: $surface; border: round $primary; }
    #fields { height: 1fr; }
    #buttons { height: auto; }
    .field { height: auto; margin: 1 0 0 0; }
    .name { text-style: bold; }
    .hint { color: $text-muted; }
    .problem { color: $text-error; display: none; }
    """

    def __init__(self, path: Path) -> None:
        """Raises SettingsError if the file cannot be read."""
        super().__init__()
        self._path = path
        settings, _ = load_settings(path)
        chosen: dict[str, object] = settings.model_dump(mode="json", exclude_unset=True)
        schema: dict[str, JsonValue] = Settings.model_json_schema()
        self._fields = list(read_fields(schema))
        self._before: dict[str, str] = {}
        self._inputs: dict[str, Input | Select[str]] = {}
        self._problems: dict[str, Static] = {}
        for field in self._fields:
            value = get_value(chosen, field.name)
            text = "" if value is None else _show(value)
            self._before[field.name] = text
            self._inputs[field.name] = _create_input(field, text)
            self._problems[field.name] = Static(classes="problem", markup=False)
        # For anything that does not belong to one field.
        self._problem = Static(classes="problem", markup=False)

    @override
    def compose(self) -> ComposeResult:
        with Vertical(id="form"):
            yield Static(f"Settings, saved in {self._path}", markup=False)
            yield Static(
                "Leave a field empty for its default. Flags win over these.",
                classes="hint",
            )
            with VerticalScroll(id="fields", can_focus=False):
                for field in self._fields:
                    with Vertical(classes="field"):
                        yield Static(field.name, classes="name", markup=False)
                        yield Static(field.description, classes="hint", markup=False)
                        yield self._inputs[field.name]
                        yield self._problems[field.name]
            yield self._problem
            with Horizontal(id="buttons"):
                yield Button("Save (Ctrl+S)", variant="primary", id="save")
                yield Button("Close (Esc)", id="close")

    @override
    def set_focus(
        self,
        widget: Widget | None,
        scroll_visible: bool = True,
        from_app_focus: bool = False,
    ) -> None:
        """Textual scrolls to the input that gets the focus. Scroll to its whole field
        instead, so that its name and description are visible too."""
        super().set_focus(widget, scroll_visible=False, from_app_focus=from_app_focus)
        for group in widget.ancestors if widget else ():
            if isinstance(group, Vertical) and group.has_class("field"):
                self.call_after_refresh(group.scroll_visible, animate=False)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "save":
            self.action_save()
        else:
            self.action_close()

    def action_close(self) -> None:
        self.dismiss(False)

    def action_save(self) -> None:
        after = {name: _read_input(widget) for name, widget in self._inputs.items()}
        changes = {
            name: text or None
            for name, text in after.items()
            if text != self._before[name]
        }
        if not changes:
            self.dismiss(False)
            return
        try:
            save_settings(self._path, changes)
        except SettingsError as error:
            self._show_problems(error)
        else:
            self.dismiss(True)

    def _show_problems(self, error: SettingsError) -> None:
        """Explain each problem below its field, and the others at the bottom."""
        for name, line in self._problems.items():
            line.update(error.problems.get(name, ""))
            line.display = name in error.problems
        others = [
            f"{name}: {problem}"
            for name, problem in error.problems.items()
            if name not in self._problems
        ]
        if not error.problems:
            others = [str(error)]
        self._problem.update("\n".join(others))
        self._problem.display = bool(others)


class _Details(BaseModel):
    """The parts of a JSON schema that the form uses."""

    definitions: dict[str, dict[str, JsonValue]] = ModelField({}, alias="$defs")
    properties: dict[str, dict[str, JsonValue]] = {}
    any_of: list[dict[str, JsonValue]] = ModelField([], alias="anyOf")
    type: str | None = None
    description: str = ""
    default: JsonValue = None
    enum: tuple[str, ...] = ()
    minimum: int | float | None = None
    exclusive_minimum: int | float | None = ModelField(None, alias="exclusiveMinimum")
    maximum: int | float | None = None


def read_fields(schema: dict[str, JsonValue]) -> Iterator[Field]:
    """List every setting in a JSON schema, going into nested groups."""
    top = _Details.model_validate(schema)

    def read(
        properties: dict[str, dict[str, JsonValue]], prefix: str
    ) -> Iterator[Field]:
        for name, schema in properties.items():
            # A setting that may be None is written as "one of these types, or null".
            kinds = [schema, *_Details.model_validate(schema).any_of]
            for kind in list(kinds):
                if isinstance(reference := kind.get("$ref"), str):
                    kinds.append(top.definitions[reference.rsplit("/", 1)[-1]])
            # Closest to the setting wins, so its own description is kept.
            merged: dict[str, JsonValue] = {}
            for kind in reversed(kinds):
                merged |= kind

            details = _Details.model_validate(merged)
            if details.properties:
                yield from read(details.properties, f"{prefix}{name}.")
                continue
            text = " ".join(details.description.split())
            default = details.default
            yield Field(
                name=prefix + name,
                description=" ".join([text, _describe_limits(details)]).strip(),
                default="default" if default is None else f"default: {_show(default)}",
                choices=("on", "off") if details.type == "boolean" else details.enum,
            )

    yield from read(top.properties, "")


def _show(value: object) -> str:
    """A setting as text. Settings also accepts "on" and "off" for true and false."""
    if isinstance(value, bool):
        return "on" if value else "off"
    return str(value)


def _describe_limits(details: _Details) -> str:
    limits: list[str] = []
    if details.minimum is not None:
        limits.append(f"at least {details.minimum}")
    if details.exclusive_minimum is not None:
        limits.append(f"more than {details.exclusive_minimum}")
    if details.maximum is not None:
        limits.append(f"at most {details.maximum}")
    return f"({', '.join(limits)})" if limits else ""


def _create_input(field: Field, text: str) -> Input | Select[str]:
    if field.choices:
        return Select(
            [(choice, choice) for choice in field.choices],
            prompt=field.default,
            value=text or Select.NULL,
        )
    return Input(text, placeholder=field.default)


def _read_input(widget: Input | Select[str]) -> str:
    if isinstance(widget, Input):
        return widget.value.strip()
    return widget.value if isinstance(widget.value, str) else ""
