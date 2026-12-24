"""Checks the rule that imports only point down."""

import ast
from pathlib import Path

import pytest

import harness

SOURCE = Path(harness.__file__).parent

# Bottom to top. Each layer may import from itself and from the ones before it. Files
# outside a layer are not checked here. cli.py is an application, see below.
LAYERS = ["ai", "agent", "coding", "frontends"]

# What an application may use: the session, and the plain data that goes in and out of
# it. Add a module here only if every application should be able to use it.
FOR_APPLICATIONS = {
    "agent.commands",
    "agent.events",
    "ai.errors",
    "ai.events",
    "ai.messages",
    "coding.session",
    "coding.settings",
    "coding.trace",
}


def test_every_folder_is_a_known_layer() -> None:
    folders = {path.parent.name for path in SOURCE.glob("*/*.py")}

    assert folders == set(LAYERS), "add new folders to LAYERS, in the right place"


@pytest.mark.parametrize("layer", LAYERS)
def test_imports_only_point_down(layer: str) -> None:
    allowed = LAYERS[: LAYERS.index(layer) + 1]

    for file in (SOURCE / layer).rglob("*.py"):
        for module in imported_modules(file):
            parts = module.split(".")
            if parts[0] == "harness":
                assert len(parts) > 1 and parts[1] in allowed, (
                    f"{file.relative_to(SOURCE)} is in {layer!r}, "
                    f"so it must not import {module}"
                )


def test_applications_only_use_the_session() -> None:
    """demo.py is left out: it creates the fake provider that cli.py passes in."""
    for file in [SOURCE / "cli.py", *(SOURCE / "frontends").rglob("*.py")]:
        for module in imported_modules(file):
            parts = module.split(".")
            if parts[0] == "harness" and parts[1] not in ("frontends", "demo"):
                assert ".".join(parts[1:3]) in FOR_APPLICATIONS, (
                    f"{file.relative_to(SOURCE)} must not import {module}. "
                    "Go through CodingSession"
                )


def imported_modules(file: Path) -> list[str]:
    """The full name of everything a file imports, without running the file."""
    modules = []
    for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules += [name.name for name in node.names]
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"{file.name}: write imports in full, without dots"
            modules += [f"{node.module}.{name.name}" for name in node.names]
    return modules
