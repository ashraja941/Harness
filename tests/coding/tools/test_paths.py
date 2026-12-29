from pathlib import Path

import pytest

from harness.agent.tools import ToolError
from harness.coding.tools.paths import find_searchable_path, name_if_searchable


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
