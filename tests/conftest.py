import sys
from collections.abc import Callable
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def home(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Give every test an empty home folder, so none reads the real settings file."""
    folder = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(folder))  # Linux and macOS
    monkeypatch.setenv("USERPROFILE", str(folder))  # Windows
    assert Path.home() == folder
    return folder


@pytest.fixture
def link_folder() -> Callable[[Path, Path], None]:
    """A function that creates a link at a path, leading to a folder."""

    def link(path: Path, target: Path) -> None:
        if sys.platform == "win32":
            # Normal Windows users may not create symlinks. A junction works too.
            import _winapi

            _winapi.CreateJunction(str(target), str(path))
        else:
            path.symlink_to(target)

    return link
