"""Package a relational Results snapshot and SQLite WebAssembly in one HTML file."""

import base64
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .relational import describe_database, populate_database

_ASSETS = Path(__file__).with_name("explorer_assets")


def _write_html(output, database, schema, title):
    def text(name):
        return (_ASSETS / name).read_text(encoding="utf-8")

    def encode(path):
        return base64.b64encode(path.read_bytes()).decode("ascii")

    # Only trusted packaged code goes into executable tags. SQL identifiers,
    # examples and the title can all contain user-controlled HTML.
    meta = json.dumps({"title": title, **schema}).replace("<", r"\u003c")
    html = (
        text("index.html")
        .replace("{{style}}", text("style.css"))
        .replace("{{worker}}", text("sql-wasm-browser.js") + "\n" + text("worker.js"))
        .replace("{{app}}", text("app.js"))
        .replace("{{license}}", text("LICENSE") + "\n" + text("AUTHORS"))
        .replace("{{wasm}}", encode(_ASSETS / "sql-wasm-browser.wasm"))
        .replace("{{database}}", encode(database))
        .replace("{{meta}}", meta)
    )
    output.write_text(html, encoding="utf-8")


def export_explorer(
    results, filename, *, columns=(), title=None, subset=None, snapshot=None
):
    """Build privately, then publish the complete page without overwriting a file."""
    path = Path(filename)
    if path.exists():
        raise FileExistsError(f"Choose a new explorer path. {path} already exists.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as directory:
        database = Path(directory) / "results.sqlite"
        with closing(sqlite3.connect(database)) as db:
            if snapshot is None:
                populate_database(db, results, columns=columns, subset=subset)
            else:
                snapshot.backup(db)
            schema = describe_database(db)
        html = Path(directory) / "index.html"
        _write_html(html, database, schema, title or path.stem.replace("_", " "))
        html.chmod(0o600)
        os.link(html, path)
    return {name: info["row_count"] for name, info in schema["tables"].items()}
