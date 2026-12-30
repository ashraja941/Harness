import os
import sys
from pathlib import Path

import pytest

from harness.agent.tools import ToolError
from harness.coding.tools.paths import (
    find_allowed_path,
    find_searchable_path,
    name_if_searchable,
)


@pytest.mark.parametrize(
    "name", [".envrc", "prod.env", "server.PEM", "a.key", "id_rsa"]
)
def test_the_usual_files_with_secrets_are_refused(tmp_path: Path, name: str) -> None:
    with pytest.raises(ToolError, match="may contain secrets"):
        find_allowed_path(tmp_path, name)


@pytest.mark.parametrize("name", ["env.py", "id_map.py", "id_rsa.pub", "keys.md"])
def test_files_with_similar_names_are_allowed(tmp_path: Path, name: str) -> None:
    assert find_allowed_path(tmp_path, name) == tmp_path / name


def test_strange_paths_are_refused_and_are_not_a_crash(tmp_path: Path) -> None:
    with pytest.raises(ToolError, match="not a usable path"):
        find_allowed_path(tmp_path, "zero\0byte")
    with pytest.raises(ToolError, match="does not exist"):
        find_searchable_path(tmp_path, "x" * 300)


def test_links_to_themselves_and_pipes_are_refused(tmp_path: Path) -> None:
    if sys.platform == "win32":  # Not a decorator, which mypy would not understand.
        pytest.skip("Windows has no such files")
    else:  # Without it, mypy on Windows calls the rest unreachable.
        (tmp_path / "loop").symlink_to("loop")
        os.mkfifo(tmp_path / "pipe")

        for name in ("loop", "pipe"):
            with pytest.raises(ToolError):
                find_searchable_path(tmp_path, name)


def test_only_existing_paths_outside_git_can_be_searched(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").touch()
    (tmp_path / ".github").mkdir()
    (tmp_path / "other" / ".GIT").mkdir(parents=True)

    assert find_searchable_path(tmp_path, ".github") == tmp_path / ".github"
    for path in (".git", ".git/config", "other/.GIT"):
        with pytest.raises(ToolError, match=r"inside \.git"):
            find_searchable_path(tmp_path, path)
    with pytest.raises(ToolError, match="does not exist"):
        find_searchable_path(tmp_path, "missing")


def test_names_only_what_the_model_may_see(tmp_path: Path) -> None:
    project = tmp_path / "project"
    (project / "src").mkdir(parents=True)
    for name in ("src/a.py", ".env", ".env.example", "../private.txt"):
        (project / name).touch()

    assert name_if_searchable(project, project / "src" / "a.py") == "src/a.py"
    assert name_if_searchable(project, project / ".env.example") == ".env.example"
    assert name_if_searchable(project, project / ".env") is None
    assert name_if_searchable(project, tmp_path / "private.txt") is None
