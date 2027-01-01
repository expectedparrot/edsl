"""Package a relational Results snapshot and SQLite WebAssembly in one HTML file."""

import base64
import json
import os
import re
import sqlite3
from contextlib import closing
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from .relational import describe_database, populate_database

_ASSETS = Path(__file__).with_name("explorer_assets")


def _preview(db, schema, title):
    """Keep a useful first screen even in file previews that strip scripts."""
    tables = schema["tables"]
    parts = [
        f"<h1>{escape(title)}</h1>",
        "<p>"
        + " · ".join(
            f"{tables[key]['row_count']:,} {key}"
            for key in ("interviews", "questions", "responses")
        )
        + "</p>",
    ]
    for key, count in db.execute(
        "SELECT result_set_id, interview_count FROM result_sets ORDER BY rowid LIMIT 20"
    ):
        parts.append(
            f"<details open><summary>{escape(key)} · {count:,} interviews</summary><ol>"
        )
        for (label,) in db.execute(
            """SELECT COALESCE(NULLIF(question_text, ''), question_name)
               FROM questions WHERE result_set_id = ? ORDER BY question_id LIMIT 10""",
            (key,),
        ):
            parts.append(f"<li>{escape(label[:240])}</li>")
        parts.append("</ol></details>")
    return "".join(parts)


def _write_html(output, database, schema, title, preview):
    def text(name):
        return (_ASSETS / name).read_text(encoding="utf-8")

    def encode(path):
        return base64.b64encode(path.read_bytes()).decode("ascii")

    # Only trusted packaged code goes into executable tags. SQL identifiers,
    # examples and the title can all contain user-controlled HTML.
    meta = json.dumps({"title": title, **schema}).replace("<", r"\u003c")
    fields = {
        "style": text("style.css"),
        "preview": preview,
        "worker": text("sql-wasm-browser.js") + "\n" + text("worker.js"),
        "app": text("app.js"),
        "license": text("LICENSE") + "\n" + text("AUTHORS"),
        "wasm": encode(_ASSETS / "sql-wasm-browser.wasm"),
        "database": encode(database),
        "meta": meta,
    }
    # Substitute once, since survey text may itself contain {{placeholders}}.
    html = re.sub(r"{{([a-z]+)}}", lambda match: fields[match[1]], text("index.html"))
    output.write_text(html, encoding="utf-8")


def export_explorer(
    results, filename, *, columns=(), title=None, subset=None, snapshot=None
):
    """Build privately, then publish the complete page without overwriting a file."""
    path = Path(filename)
    if path.exists():
        raise FileExistsError(f"Choose a new explorer path. {path} already exists.")
    path.parent.mkdir(parents=True, exist_ok=True)
    title = str(title or path.stem.replace("_", " "))
    with TemporaryDirectory(dir=path.parent) as directory:
        database = Path(directory) / "results.sqlite"
        with closing(sqlite3.connect(database)) as db:
            if snapshot is None:
                populate_database(db, results, columns=columns, subset=subset)
            else:
                snapshot.backup(db)
            schema = describe_database(db)
            preview = _preview(db, schema, title)
        html = Path(directory) / "index.html"
        _write_html(html, database, schema, title, preview)
        html.chmod(0o600)
        os.link(html, path)
    return {name: info["row_count"] for name, info in schema["tables"].items()}
