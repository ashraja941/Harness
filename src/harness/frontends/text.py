"""Making text from a model or a file safe to show.

It could contain control characters, which can change how the terminal behaves, such as
its title or its colours. Libraries pass some of them on, so we remove them first.
"""

import unicodedata

MAX_LINE_LENGTH = 80


def remove_controls(text: str) -> str:
    """Remove control characters, but keep line breaks and tabs."""
    return "".join(
        char for char in text if char in "\n\t" or unicodedata.category(char) != "Cc"
    )


def one_line(text: str) -> str:
    """Fit text on one short line."""
    printable = "".join(char if char.isprintable() else " " for char in text)
    line = " ".join(printable.split())
    if len(line) > MAX_LINE_LENGTH:
        return line[: MAX_LINE_LENGTH - 3] + "..."
    return line
