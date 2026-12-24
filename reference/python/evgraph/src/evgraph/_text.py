"""Makes text from elsewhere safe to print. Used by packs and reporters, so it imports neither."""

from __future__ import annotations


def one_line(text: str) -> str:
    """The text without control characters, line breaks or repeated spaces."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())
