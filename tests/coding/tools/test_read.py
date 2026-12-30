import sys
import tracemalloc
from collections.abc import Callable
from pathlib import Path

import pytest

import harness.coding.tools.read
from harness.agent.tools import ToolError
from harness.coding.tools.read import (
    LONG_LINE_CHARACTERS,
    MAX_BYTES,
    MAX_LINES,
    ReadOptions,
    create_read_tool,
)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "project"
    (folder / "src").mkdir(parents=True)
    (folder / "README.md").write_text("# Harness\n", encoding="utf-8")
    (folder / "src" / "main.py").write_text("print('hé')\n", encoding="utf-8")
    (folder / ".env").write_text("KEY=secret", encoding="utf-8")
    (tmp_path / "private.txt").write_text("secret", encoding="utf-8")
    return folder


async def read(
    project: Path, path: str, options: ReadOptions | None = None, **part: int
) -> str:
    tool = create_read_tool(project, options or ReadOptions())
    return await tool.run({"path": path, **part})


async def refusal(project: Path, path: str, **part: int) -> str:
    with pytest.raises(ToolError) as error:
        await read(project, path, None, **part)
    return str(error.value)


async def test_reads_files_in_the_project(project: Path) -> None:
    assert await read(project, "README.md") == "# Harness\n"
    assert await read(project, "src/main.py") == "print('hé')\n"
    assert await read(project, "src/../README.md") == "# Harness\n"
    assert await read(project, str(project / "README.md")) == "# Harness\n"


async def test_windows_files_look_the_same_as_others(project: Path) -> None:
    (project / "windows.txt").write_bytes(b"\xef\xbb\xbfone\r\ntwo\r\n")

    assert await read(project, "windows.txt") == "one\ntwo\n"


@pytest.mark.parametrize("encoding", ["utf-16-le", "utf-16-be"])
async def test_reads_utf_16_like_any_other_text(project: Path, encoding: str) -> None:
    # The byte of a line break is also inside U+0A0A and U+0D0A, which are letters.
    text = "\ufeffcaf\u00e9\r\n\u0a0a\u0d0a\r\n\U0001f600\r\n"
    (project / "utf16.txt").write_bytes(text.encode(encoding))

    assert await read(project, "utf16.txt") == "caf\u00e9\n\u0a0a\u0d0a\n\U0001f600\n"
    assert await read(project, "utf16.txt", offset=2, limit=1) == (
        "\u0a0a\u0d0a\n\n[Lines 2-2 of 3. Continue with offset=3.]"
    )


async def test_reads_a_long_utf_16_file_in_parts(project: Path) -> None:
    lines = [f"line {number}\n" for number in range(1, MAX_LINES + 3)]
    (project / "utf16.txt").write_text("".join(lines), encoding="utf-16")

    first = await read(project, "utf16.txt")
    rest = await read(project, "utf16.txt", offset=MAX_LINES + 1)

    assert first.startswith("".join(lines[:MAX_LINES]) + "\n[")
    assert rest == "".join(lines[MAX_LINES:])


async def test_refuses_utf_16_that_it_cannot_convert(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    whole = "text".encode("utf-16")
    (project / "half.txt").write_bytes(whole + b"a")
    # Half of a character that needs two pairs of bytes.
    (project / "pair.txt").write_bytes(b"\xff\xfe\x00\xd8a\x00")
    (project / "large.txt").write_bytes(whole + "s".encode("utf-16-le"))
    (project / "fits.txt").write_bytes(whole)
    # The marker of UTF-32 begins with the one of UTF-16.
    (project / "utf32.txt").write_bytes("text".encode("utf-32"))
    monkeypatch.setattr(harness.coding.tools.read, "MAX_UTF16_BYTES", len(whole))

    assert "too large" in await refusal(project, "large.txt")
    assert await read(project, "fits.txt") == "text"

    monkeypatch.undo()
    assert "damaged at byte 10" in await refusal(project, "half.txt")
    assert "damaged at byte 2" in await refusal(project, "pair.txt")
    assert await refusal(project, "utf32.txt") == "utf32.txt is not a text file."


async def test_says_when_a_file_is_empty(project: Path) -> None:
    (project / "empty.txt").touch()
    (project / "only_marker.txt").write_bytes(b"\xff\xfe")

    assert await read(project, "empty.txt") == "(The file is empty.)"
    assert await read(project, "only_marker.txt") == "(The file is empty.)"


async def test_refuses_paths_outside_the_project(project: Path) -> None:
    outside = project.parent / "private.txt"

    for path in ("../private.txt", "src/../../private.txt", str(outside), ".."):
        assert "outside the project folder" in await refusal(project, path)


async def test_refuses_links_that_lead_outside_the_project(
    project: Path, link_folder: Callable[[Path, Path], None]
) -> None:
    link_folder(project / "link", project.parent)
    assert (project / "link" / "private.txt").exists()

    assert "outside the project folder" in await refusal(project, "link/private.txt")


async def test_refuses_env_files(project: Path) -> None:
    (project / ".env.local").write_text("KEY=secret", encoding="utf-8")
    (project / ".env.example").write_text("KEY=", encoding="utf-8")
    (project / "src" / ".ENV").write_text("KEY=secret", encoding="utf-8")

    for path in (".env", "src/../.env", ".env.local", ".ENV", "src/.ENV", "src/.env"):
        assert "may contain secrets" in await refusal(project, path)
    assert await read(project, ".env.example") == "KEY="


@pytest.mark.skipif(sys.platform != "win32", reason="these names only work on Windows")
async def test_refuses_other_windows_names_for_env_files(project: Path) -> None:
    for path in (".env.", ".env ", ".env::$DATA", ".env:other"):
        assert "may contain secrets" in await refusal(project, path)


async def test_explains_files_it_cannot_read(project: Path) -> None:
    (project / "zeros.bin").write_bytes(b"\0\0\0")

    assert await refusal(project, "nope.txt") == "nope.txt does not exist."
    assert await refusal(project, "src") == "src is a folder, not a file."
    assert await refusal(project, "zeros.bin") == "zeros.bin is not a text file."


@pytest.mark.parametrize(
    ("content", "shown"),
    [
        # What `Set-Content` of PowerShell 5 writes.
        ("caf\u00e9\r\nna\u00efve\r\n".encode("cp1252"), "caf\ufffd\nna\ufffdve\n"),
        ("caf\u00e9".encode()[:-1], "caf\ufffd"),  # Ends halfway a character.
    ],
)
async def test_shows_what_it_can_of_text_in_another_encoding(
    project: Path, content: bytes, shown: str
) -> None:
    (project / "old.txt").write_bytes(content)

    assert await read(project, "old.txt") == (
        f"{shown}\n[This file is not valid UTF-8. Each \ufffd is a character that "
        "could not be read.]"
    )


async def test_valid_utf_8_gets_no_note_about_its_encoding(project: Path) -> None:
    (project / "a.txt").write_text("\ufffd is allowed\n", encoding="utf-8")

    assert await read(project, "a.txt") == "\ufffd is allowed\n"


async def test_refuses_files_of_which_little_can_be_read(project: Path) -> None:
    russian = "\u041f\u0440\u0438\u0432\u0435\u0442, \u043c\u0438\u0440\n"
    (project / "russian.txt").write_bytes(russian.encode("cp1251"))
    (project / "unknown.bin").write_bytes(b"\1\0\2\nthis part is \xff text\n")

    assert "not in UTF-8 or UTF-16" in await refusal(project, "russian.txt")
    for part in ({}, {"offset": 2}):
        assert await refusal(project, "unknown.bin", **part) == (
            "unknown.bin is not a text file."
        )


async def test_says_what_a_file_is_whatever_its_name(project: Path) -> None:
    (project / "notes.txt").write_bytes(b"\x89PNG\r\n\x1a\n\x00\xff")
    # A PDF can begin with a lot of plain text, so it must not be shown as text.
    (project / "report.md").write_bytes(b"%PDF-1.7\nplain text\n")

    assert await refusal(project, "notes.txt") == (
        "notes.txt is a PNG image. Images cannot be shown yet."
    )
    for part in ({}, {"offset": 2}):
        assert await refusal(project, "report.md", **part) == (
            "report.md is a PDF document. This tool only reads text."
        )


async def test_reads_part_of_a_file(project: Path) -> None:
    # The last line has no line break, and still counts.
    (project / "five.txt").write_bytes(b"one\ntwo\r\nthree\nfour\nfive")

    assert await read(project, "five.txt", limit=2) == (
        "one\ntwo\n\n[Lines 1-2 of 5. Continue with offset=3.]"
    )
    assert await read(project, "five.txt", offset=2, limit=2) == (
        "two\nthree\n\n[Lines 2-3 of 5. Continue with offset=4.]"
    )
    assert await read(project, "five.txt", offset=4) == "four\nfive"
    assert await read(project, "five.txt", limit=5) == "one\ntwo\nthree\nfour\nfive"


async def test_refuses_lines_that_do_not_exist(project: Path) -> None:
    (project / "two.txt").write_text("one\ntwo\n", encoding="utf-8")
    (project / "empty.txt").touch()

    for offset in (3, 9):
        assert await refusal(project, "two.txt", offset=offset) == (
            f"two.txt has no line {offset}. It has 2 in total."
        )
    assert "has 0 in total" in await refusal(project, "empty.txt", offset=2)
    assert "offset" in await refusal(project, "two.txt", offset=0)
    assert "limit" in await refusal(project, "two.txt", limit=0)


async def test_returns_at_most_the_maximum_number_of_lines(project: Path) -> None:
    full = "x\n" * MAX_LINES
    (project / "full.txt").write_text(full, encoding="utf-8")
    (project / "over.txt").write_text(full + "last\n", encoding="utf-8")

    note = f"\n[Lines 1-{MAX_LINES} of 2001. Continue with offset=2001.]"
    assert await read(project, "full.txt") == full
    assert await read(project, "over.txt") == full + note
    assert await read(project, "over.txt", limit=MAX_LINES + 1) == full + note
    assert await read(project, "over.txt", offset=2001) == "last\n"


async def test_returns_at_most_the_maximum_size_in_whole_lines(project: Path) -> None:
    half = "x" * (MAX_BYTES // 2 - 1) + "\n"
    (project / "full.txt").write_bytes((half * 2).encode())
    (project / "over.txt").write_bytes((half * 2 + "last\n").encode())

    assert await read(project, "full.txt") == half * 2
    assert await read(project, "over.txt") == (
        half * 2 + "\n[Lines 1-2 of 3. Continue with offset=3.]"
    )


async def test_cuts_a_line_that_is_too_long(project: Path) -> None:
    long = "a" + "€" * MAX_BYTES
    with pytest.raises(UnicodeDecodeError):  # The bytes we keep end inside a "€".
        long.encode()[: MAX_BYTES + 1].decode()
    (project / "long.txt").write_bytes(f"short\n{long}\nlast".encode())
    (project / "only.txt").write_bytes(long.encode())

    start = long[:LONG_LINE_CHARACTERS] + "\n\n"
    assert await read(project, "long.txt") == (
        "short\n\n[Lines 1-1 of 3. Continue with offset=2.]"
    )
    assert await read(project, "long.txt", offset=2) == (
        f"{start}[Line 2 is too long. Only its first 2000 characters are shown.]\n"
        "[Lines 2-2 of 3. Continue with offset=3.]"
    )
    assert await read(project, "long.txt", offset=3) == "last"
    assert await read(project, "only.txt") == (
        f"{start}[Line 1 is too long. Only its first 2000 characters are shown.]"
    )


async def test_does_not_keep_a_huge_file_in_memory(project: Path) -> None:
    size = 20_000_000
    (project / "lines.txt").write_bytes(b"0123456789abcde\n" * (size // 16))
    (project / "one_line.txt").write_bytes(b"x" * size)

    tracemalloc.start()
    try:
        assert "of 1250000." in await read(project, "lines.txt")
        await read(project, "one_line.txt")
        _, most = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert most < size / 4


async def test_can_number_the_lines(project: Path) -> None:
    # "\f" and "\u2028" are not line breaks here, although splitlines() thinks so.
    text = "one\r\n\ntwo\fthree\u2028four\nlast"
    (project / "four.txt").write_bytes(text.encode())
    (project / "empty.txt").touch()
    (project / "long.txt").write_text("x" * (MAX_BYTES + 1), encoding="utf-8")
    options = ReadOptions(line_numbers=True)

    assert await read(project, "four.txt", options) == (
        "1: one\n2: \n3: two\fthree\u2028four\n4: last"
    )
    assert await read(project, "four.txt", options, offset=2, limit=1) == (
        "2: \n\n[Lines 2-2 of 4. Continue with offset=3.]"
    )
    assert await read(project, "empty.txt", options) == "(The file is empty.)"
    assert (await read(project, "long.txt", options)).startswith("1: xxx")


def test_the_model_is_told_about_line_numbers_only_when_they_are_on(
    project: Path,
) -> None:
    on = create_read_tool(project, ReadOptions(line_numbers=True))
    off = create_read_tool(project, ReadOptions())

    assert "not part of the file" in on.spec.description
    assert "number" not in off.spec.description


async def test_can_leave_out_the_total(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def count_lines(file: object) -> int:
        raise AssertionError("the rest of the file was scanned")

    monkeypatch.setattr("harness.coding.tools.read._count_lines", count_lines)
    (project / "three.txt").write_text("one\ntwo\nthree\n", encoding="utf-8")
    options = ReadOptions(show_total=False)

    assert await read(project, "three.txt", options, limit=2) == (
        "one\ntwo\n\n[Lines 1-2, and there are more. Continue with offset=3.]"
    )
    assert await read(project, "three.txt", options, limit=3) == "one\ntwo\nthree\n"
