"""File-valued fields in local ScenarioList packages."""

from base64 import b64decode
from hashlib import sha256
from pathlib import Path, PureWindowsPath

import click

from edsl.cli_shared import EXIT_VALIDATION, error, load_any_object, output


def embed_file_columns(scenarios, columns, directory, id_field):
    from edsl import FileStore

    columns = tuple(dict.fromkeys(columns))
    keys = {key for row in scenarios for key in row}
    required = set(columns)
    if id_field:
        required.add(id_field)
    if missing := sorted(required - keys):
        error("VALIDATION_ERROR", f"Unknown columns: {', '.join(missing)}.",
              suggestion=f"Available imported fields: {', '.join(sorted(keys))}.",
              exit_code=EXIT_VALIDATION)

    issues = []
    files = {}
    for number, row in enumerate(scenarios, start=1):
        for column in columns:
            value = row.get(column)
            path = None
            if isinstance(value, str) and value.strip() and not Path(value).is_absolute():
                try:
                    candidate = (directory / value).resolve()
                    if candidate.is_relative_to(directory) and candidate.is_file():
                        path = candidate
                except (ValueError, OSError, RuntimeError):
                    pass  # Invalid filesystem paths and symlink loops belong in the row report.
            if path is None:
                issue = {"record": number, "field": column, "path": value}
                if id_field:
                    issue["record_id"] = row.get(id_field)
                issues.append(issue)
                continue
            if path not in files:
                files[path] = FileStore(str(path), extracted_text="")
            row[column] = files[path]
    if issues:
        error("VALIDATION_ERROR", f"{len(issues)} attachment references could not be embedded.",
              suggestion="Check each record and use a relative path to an existing file inside the table's directory.",
              details=issues, exit_code=EXIT_VALIDATION)


@click.command("files")
@click.argument("source", type=click.Path(exists=True))
@click.option("--id-field", help="Include the value of this scenario field beside each attachment.")
@click.option("--limit", type=click.IntRange(min=0), default=20, show_default=True, help="Maximum entries to return. Zero shows all.")
def scenario_files(source, id_field, limit):
    """List top-level file fields with their embedded byte counts and SHA-256 digests."""
    from edsl import FileStore, ScenarioList

    try:
        obj = load_any_object(source, preview=True)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        error("VALIDATION_ERROR", f"Cannot read ScenarioList: {exc}", exit_code=EXIT_VALIDATION)
    if not isinstance(obj, ScenarioList):
        error("VALIDATION_ERROR", "Expected a ScenarioList.", exit_code=EXIT_VALIDATION)
    if id_field and not any(id_field in row for row in obj):
        error("VALIDATION_ERROR", f"Unknown ID field: {id_field}.", exit_code=EXIT_VALIDATION)
    entries = []
    total = 0
    for number, row in enumerate(obj, start=1):
        for key, value in row.items():
            if not isinstance(value, FileStore):
                continue
            total += 1
            if limit and len(entries) >= limit:
                continue
            stored = value.base64_string
            try:
                content = b64decode(stored, validate=True) if stored not in ("offloaded", None) else None
            except (ValueError, TypeError):
                error("VALIDATION_ERROR", f"Record {number}, field {key!r} contains invalid encoded file data.", exit_code=EXIT_VALIDATION)
            name = value.get("path")
            entry = {
                "record": number, "field": key, "name": PureWindowsPath(name).name if name else None,
                "mime_type": value.mime_type, "embedded": content is not None,
                "size_bytes": len(content) if content is not None else None,
                "sha256": sha256(content).hexdigest() if content is not None else None,
            }
            if id_field:
                identifier = row.get(id_field)
                if not isinstance(identifier, (str, int, float, bool, type(None))):
                    error("VALIDATION_ERROR", f"Record {number}: choose a scalar ID field.", exit_code=EXIT_VALIDATION)
                entry["record_id"] = identifier
            entries.append(entry)
    output({"files": entries, "attachment_count": total, "returned": len(entries), "truncated": len(entries) < total})
