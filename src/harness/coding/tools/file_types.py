"""Recognizes files that are not text, by how they start. A name can be wrong."""

LONGEST_START = 512
"""How many bytes of a file `recognize` needs, if it has that many."""

_IMAGES = {
    b"\x89PNG\r\n\x1a\n": "a PNG image",
    b"\xff\xd8\xff": "a JPEG image",
    b"GIF87a": "a GIF image",
    b"GIF89a": "a GIF image",
}
_OTHERS = {
    b"%PDF-": "a PDF document",
    b"PK\x03\x04": "a zip archive",
    b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1": "an old Office document",
    b"\x1f\x8b": "a gzip archive",
    b"7z\xbc\xaf\x27\x1c": "a 7z archive",
    b"SQLite format 3\0": "a SQLite database",
    b"\x7fELF": "a program",
    b"\xcf\xfa\xed\xfe": "a macOS program",
    b"\xca\xfe\xba\xbe": "a macOS program or a Java class",
}


def recognize(start: bytes) -> str | None:
    """What a file is and why it cannot be read, to follow "The file is".

    None if it may be text, or if it is something else that we do not know.
    """
    for signature, kind in _IMAGES.items():
        if start.startswith(signature):
            return f"{kind}. Images cannot be shown yet."
    if start.startswith(b"RIFF") and start[8:12] == b"WEBP":
        return "a WebP image. Images cannot be shown yet."

    for signature, kind in _OTHERS.items():
        if start.startswith(signature):
            if kind == "a zip archive" and b"[Content_Types].xml" in start:
                kind = "an Office document"  # These are zip archives inside.
            return f"{kind}. This tool only reads text."
    # Text can start with these two letters too, but it has no zero bytes.
    if start.startswith(b"MZ") and b"\0" in start:
        return "a Windows program. This tool only reads text."
    return None
