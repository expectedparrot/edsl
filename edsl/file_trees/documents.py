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
    return json.loads(parsed.stdout)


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
