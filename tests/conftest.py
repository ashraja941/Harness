import sys
from collections.abc import Callable
from pathlib import Path

import httpx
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


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse every real request, so that a bug can never send one or cost money."""

    def refuse(transport: object, request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"A test tried to connect to {request.url.host}")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse)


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
