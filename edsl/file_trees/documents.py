"""Markdown source selection, Pandoc parsing, and revision-local image lookup."""

from __future__ import annotations

import json
import posixpath
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

from edsl.utilities.pandoc import pandoc_path


def select_markdown(tree, source):
    candidates = [
        name for name in tree if Path(name).suffix.lower() in {".md", ".markdown"}
    ]
    if not candidates:
        raise ValueError("This FileTree contains no Markdown files (.md or .markdown).")
    if source is None and len(candidates) == 1:
        return candidates[0]
    if source not in candidates:
        reason = (
            "Multiple Markdown files"
            if source is None
            else f"Unknown Markdown source {source!r}"
        )
        raise ValueError(f"{reason}. Set source= to one of: {', '.join(candidates)}")
    return source


def read_document(tree, source, *, reader="markdown"):
    content = tree[source]
    if isinstance(content, bytes):
        content = content.decode("utf-8-sig")
    parsed = subprocess.run(
        [pandoc_path(), "--sandbox", "--from", reader, "--to=json"],
        input=content,
        encoding="utf-8",
        capture_output=True,
        check=True,
    )
    document = json.loads(parsed.stdout)
    for node in nodes(document):
        if node["t"] == "Table":
            _fit_columns(node["c"])
    return document


def _text(value):
    """Return about as much text as a Pandoc node, or list of nodes, shows."""
    if isinstance(value, list):
        return "".join(map(_text, value))
    if isinstance(value, dict):
        if value.get("t") in {"Space", "SoftBreak", "LineBreak"}:
            return " "
        if value.get("t") == "Code":  # monospaced, so wider than the same prose
            code = value["c"][1]
            return code + "x" * (len(code) // 4)
        if value.get("t") in {"Link", "Image"}:  # not the address
            return _text(value["c"][1])
        return _text(value.get("c", ""))
    return value if isinstance(value, str) else ""


def _fit_columns(table):
    """Size a table's columns by their text when the source gives no sizes.

    Pandoc sizes wide pipe tables by the dashes under the header. Writers mostly
    put the same few under each, which makes a number as wide as a paragraph.
    """
    _, _, columns, head, bodies, foot = table
    widths = [width.get("c") for _, width in columns]
    if len(widths) < 2 or None in widths or max(widths) - min(widths) > 1e-6:
        return
    rows = [*head[1], *foot[1]]
    for body in bodies:
        rows += [*body[2], *body[3]]
    longest, total = [4] * len(widths), [4] * len(widths)
    for _, cells in rows:
        if len(cells) != len(widths):  # a cell spans columns
            return
        for i, cell in enumerate(cells):
            text = _text(cell[4])
            longest[i] = max(longest[i], *map(len, text.split()), 0)
            total[i] = max(total[i], len(text))
    # Long text wraps, so past 45 characters more of it earns no more room.
    sizes = [max(word, min(text, 45)) + 2 for word, text in zip(longest, total)]
    for (_, width), size in zip(columns, sizes):
        width["c"] = sum(widths) * size / sum(sizes)


def nodes(value):
    """Walk Pandoc nodes, including nested tables, captions and metadata."""
    if isinstance(value, dict):
        if "t" in value and "c" in value:
            yield value
        for child in value.values():
            yield from nodes(child)
    elif isinstance(value, list):
        for child in value:
            yield from nodes(child)


def image_path(tree, source, uri):
    ref = urlsplit(uri)
    if ref.scheme == "data":
        return None
    path = posixpath.normpath(
        posixpath.join(posixpath.dirname(source), unquote(ref.path))
    )
    if ref.scheme or ref.netloc or path not in tree:
        raise ValueError(
            f"{source}: image {uri!r} does not name a file in this revision"
        )
    return path
