import io
import sys
import zipfile
from pathlib import Path

import pytest

from harness.coding.tools.file_types import LONGEST_START, recognize


def create_zip(first_file: str) -> bytes:
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w") as archive:
        archive.writestr(first_file, "x")
    return content.getvalue()


@pytest.mark.parametrize(
    ("start", "kind"),
    [
        (b"\x89PNG\r\n\x1a\n\0", "a PNG image"),
        (b"\xff\xd8\xff\xe0", "a JPEG image"),
        (b"GIF89a\1\0", "a GIF image"),
        (b"RIFF\x24\0\0\0WEBPVP8 ", "a WebP image"),
        (b"%PDF-1.7", "a PDF document"),
        (create_zip("a.txt"), "a zip archive"),
        (create_zip("[Content_Types].xml"), "an Office document"),
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "an old Office document"),
        (b"\x1f\x8b\x08", "a gzip archive"),
        (b"7z\xbc\xaf\x27\x1c", "a 7z archive"),
        (b"SQLite format 3\0", "a SQLite database"),
        (b"\x7fELF\2", "a program"),
        (b"MZ\x90\0", "a Windows program"),
        (b"\xcf\xfa\xed\xfe\x0c", "a macOS program"),
        (b"\xca\xfe\xba\xbe\0", "a macOS program or a Java class"),
    ],
)
def test_recognizes_files_that_are_not_text(start: bytes, kind: str) -> None:
    result = recognize(start)

    assert result is not None and result.startswith(f"{kind}. ")


def test_recognizes_the_python_that_runs_this() -> None:
    with Path(sys.executable).open("rb") as file:
        result = recognize(file.read(LONGEST_START))

    assert result is not None and "program" in result


@pytest.mark.parametrize(
    "text", ["", "MZ is how Windows programs start", "RIFF", "PK", "GIF images", "é"]
)
def test_leaves_text_alone(text: str) -> None:
    assert recognize(text.encode()) is None
