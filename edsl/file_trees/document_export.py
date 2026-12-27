"""Export a FileTree Markdown document with portable image data URIs."""

from __future__ import annotations

import base64
from functools import lru_cache
import html
from html.parser import HTMLParser
import json
import mimetypes
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit

from edsl.cli_shared import private_output
from edsl.utilities.pandoc import pandoc_missing, pandoc_path

from .documents import image_path, nodes, read_document, select_markdown


def _srcset(value, embed):
    # A candidate URL can contain commas (notably data: URIs). Whitespace
    # separates the URL from its optional density or width descriptor.
    candidates = []
    remaining = value.strip(" ,\t\n\r\f")
    while remaining:
        match = re.match(r"\S+", remaining)
        url = match.group()
        remaining = remaining[match.end() :]
        descriptor = ""
        if url.endswith(","):
            url = url.rstrip(",")
        else:
            descriptor, _, remaining = remaining.partition(",")
        candidates.append(" ".join(filter(None, (embed(url), descriptor.strip()))))
        remaining = remaining.lstrip(" ,\t\n\r\f")
    return ", ".join(candidates)


class _HTMLImages(HTMLParser):
    """Replace image-bearing HTML start tags while retaining surrounding markup."""

    def __init__(self, markup, embed):
        super().__init__(convert_charrefs=False)
        self.embed = embed
        self.edits = []
        self.lines = [0, *(m.end() for m in re.finditer("\n", markup))]
        self.feed(markup)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag not in {"img", "source", "image"}:
            return
        updated = []
        changed = False
        for name, value in attrs:
            if value and (
                (tag == "img" and name == "src")
                or (tag == "image" and name in {"href", "xlink:href"})
            ):
                value = self.embed(value)
                changed = True
            elif value and tag in {"img", "source"} and name == "srcset":
                value = _srcset(value, self.embed)
                changed = True
            updated.append(
                name if value is None else f'{name}="{html.escape(value, quote=True)}"'
            )
        if changed:
            line, column = self.getpos()
            start = self.lines[line - 1] + column
            original = self.get_starttag_text()
            end = " />" if original.endswith("/>") else ">"
            self.edits.append(
                (start, start + len(original), "<" + " ".join([tag, *updated]) + end)
            )

    def rewrite(self, markup):
        parts = []
        offset = 0
        for start, end, tag in self.edits:
            parts.extend((markup[offset:start], tag))
            offset = end
        parts.append(markup[offset:])
        return "".join(parts)


DOCUMENT_FORMATS = {
    ".md": "markdown",
    ".markdown": "markdown",
    ".html": "html",
    ".htm": "html",
    ".docx": "docx",
}


def prepare_document(tree, source, *, embed_images, markdown_images_only=False):
    """Resolve image references from the parsed source and optionally embed their bytes."""
    referenced = set()

    @lru_cache(maxsize=None)
    def data_uri(path):
        data = tree[path]
        if isinstance(data, str):
            data = data.encode("utf-8")
        media_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
        return f"data:{media_type};base64," + base64.b64encode(data).decode("ascii")

    def embed(uri):
        if uri.startswith("#"):  # Inline SVG fragment in the document itself.
            return uri
        path = image_path(tree, source, uri)
        if path is None:
            return uri
        referenced.add(path)
        if not embed_images:
            return uri
        fragment = urlsplit(uri).fragment
        return data_uri(path) + ("#" + fragment if fragment else "")

    try:
        doc = read_document(tree, source)
        for node in nodes(doc):
            if node["t"] == "Image":
                target = node["c"][2]
                target[0] = embed(target[0])
            elif markdown_images_only and node["t"] in {"RawInline", "RawBlock"}:
                # Word cannot embed raw HTML. Never pass through raw OpenXML.
                node["c"] = ["html", ""]
            elif node["t"] in {"RawInline", "RawBlock"} and node["c"][0] == "html":
                markup = node["c"][1]
                node["c"][1] = _HTMLImages(markup, embed).rewrite(markup)

        return doc, sorted(referenced)
    except FileNotFoundError as exc:
        if exc.filename != "pandoc":
            raise
        raise RuntimeError(pandoc_missing("FileTree document export")) from exc
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"Could not export {source}: {exc.stderr.strip()}") from exc


def write_document(doc, source, destination, fmt, *, font=None):
    writer = {"markdown": "markdown-raw_attribute", "html": "html5", "docx": "docx"}[
        fmt
    ]
    command = [
        pandoc_path(),
        "--sandbox",
        "--from=json",
        "--to",
        writer,
        "--standalone",
        "--wrap=none",
    ]
    if fmt == "docx":
        # Pandoc otherwise emits a successful document with missing figures.
        command.append("--fail-if-warnings")
    if fmt == "html" and not (doc["meta"].get("title") or doc["meta"].get("pagetitle")):
        command.extend(["--metadata", f"pagetitle={Path(source).stem}"])
    if font:
        command.extend(["--variable", f"mainfont={font}"])
    try:
        with private_output(destination) as temporary:
            subprocess.run(
                [*command, "--output", str(temporary)],
                input=json.dumps(doc),
                encoding="utf-8",
                capture_output=True,
                check=True,
            )
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"Could not export {source}: {exc.stderr.strip()}") from exc


def export_document(tree, output_path, source):
    destination = Path(output_path)
    fmt = DOCUMENT_FORMATS.get(destination.suffix.lower())
    if fmt is None:
        raise ValueError("Choose a .md, .markdown, .html, .htm or .docx output path.")
    source = select_markdown(tree, source)
    doc, _ = prepare_document(
        tree, source, embed_images=True, markdown_images_only=fmt == "docx"
    )
    write_document(doc, source, destination, fmt)
    return destination
