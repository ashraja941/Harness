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
