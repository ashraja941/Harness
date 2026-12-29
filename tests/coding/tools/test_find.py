from collections.abc import Callable
from pathlib import Path

import pytest

from harness.agent.tools import ToolError
from harness.coding.tools.find import MAX_FILES, create_find_tool


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "project"
    for name in (
        "README.md",
        "src/app/main.py",
        "src/app/view.ts",
        "src/setup.py",
        ".github/ci.yml",
        "build/out.py",
        "src/debug.log",
        ".git/config",
        ".env",
        ".env.example",
        "../private.py",
    ):
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    (folder / ".gitignore").write_text("build/\n*.log\n", encoding="utf-8")
    return folder


async def find(project: Path, **arguments: str) -> list[str]:
    return (await create_find_tool(project).run({**arguments})).split("\n")


async def refusal(project: Path, **arguments: str) -> str:
    with pytest.raises(ToolError) as error:
        await find(project, **arguments)
    return str(error.value)


async def test_lists_one_folder(project: Path) -> None:
    assert await find(project) == [
        ".env.example",
        ".github/",
        ".gitignore",
        "README.md",
        "src/",
    ]
    assert await find(project, path="src") == ["src/app/", "src/setup.py"]
    assert await find(project, path="README.md") == ["README.md"]


async def test_finds_files_by_pattern(project: Path) -> None:
    python = ["src/app/main.py", "src/setup.py"]

    for pattern in ("*.py", "src/**/*.py", "./src/**/*.py"):
        assert await find(project, pattern=pattern) == python
    assert await find(project, pattern="app/*.{py,ts}", path="src") == [
        "src/app/main.py",
        "src/app/view.ts",
    ]
    assert await find(project, pattern="*.rs") == ["No files."]


async def test_a_pattern_does_not_uncover_ignored_or_secret_files(
    project: Path,
) -> None:
    everything = await find(project, pattern="**")

    assert everything == [
        ".env.example",
        ".github/ci.yml",
        ".gitignore",
        "README.md",
        "src/app/main.py",
        "src/app/view.ts",
        "src/setup.py",
    ]
    for pattern in ("*.log", "build/**", ".env", ".git/**"):
        assert await find(project, pattern=pattern) == ["No files."]


async def test_refuses_what_the_model_may_not_see(
    project: Path, link_folder: Callable[[Path, Path], None]
) -> None:
    link_folder(project / "link", project.parent)

    assert "outside the project" in await refusal(project, path="..")
    assert "outside the project" in await refusal(project, path="link")
    assert "inside .git" in await refusal(project, path=".git")
    assert "does not exist" in await refusal(project, path="missing")
    assert "unclosed" in await refusal(project, pattern="{a")
    assert "link/" not in await find(project)


async def test_stops_at_the_maximum(project: Path) -> None:
    many = project / "many"
    many.mkdir()
    for number in range(MAX_FILES):
        (many / f"{number}.txt").touch()
    assert len(await find(project, path="many")) == MAX_FILES

    (many / "one more.txt").touch()
    lines = await find(project, path="many")
    assert len(lines) == MAX_FILES + 2
    assert lines[-1].startswith(f"[Only the first {MAX_FILES} results.")
