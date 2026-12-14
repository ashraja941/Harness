"""Checks the rule that imports only point down."""

import ast
from pathlib import Path

import pytest

import harness

SOURCE = Path(harness.__file__).parent

# Bottom to top. Each layer may import from itself and from the ones before it. Files
# outside a layer, such as cli.py, connect the layers, so they may import anything.
LAYERS = ["ai", "agent", "coding", "frontends"]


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
