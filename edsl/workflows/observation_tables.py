"""Declarative tables projected only from already-authorized observation views."""

import json


def validate_tables(tables, targets):
    if not isinstance(tables, list):
        raise ValueError("Observation tables must be a list")
    names = set()
    for spec in tables:
        common = {"name", "title", "target"}
        if not isinstance(spec, dict):
            raise ValueError("Observation table must be an object")
        fields = set(spec) - {"announce_new_rows", "collapsed"}
        if "collapsed" in spec and type(spec["collapsed"]) is not bool:
            raise ValueError("Table collapsed must be Boolean")
        if "announce_new_rows" in spec and type(spec["announce_new_rows"]) is not bool:
            raise ValueError("announce_new_rows must be Boolean")
        if fields == common | {"fields"}:
            if spec.get("announce_new_rows"):
                raise ValueError("New-row announcements require a record table")
            columns = spec["fields"]
        elif fields == common | {"rows", "columns", "empty_text"}:
            columns = spec["columns"]
            if not isinstance(spec["rows"], str) or not spec["rows"].strip():
                raise ValueError("Table rows must name a field in the participant view")
            if (
                not isinstance(spec["empty_text"], str)
                or not spec["empty_text"].strip()
            ):
                raise ValueError("Table empty_text must be nonempty")
        else:
            raise ValueError(
                "Use fields for a value table, or rows, columns and empty_text for a record table"
            )
        if any(not isinstance(spec.get(k), str) or not spec[k].strip() for k in common):
            raise ValueError("Table name, title and target must be nonempty strings")
        if spec["target"] not in targets:
            raise ValueError("Table target must be an observed state-read target")
        if spec["name"] in names:
            raise ValueError("Observation table names must be distinct")
        names.add(spec["name"])
        if not isinstance(columns, list) or not columns:
            raise ValueError("Tables require at least one field or column")
        selected = set()
        for column in columns:
            if (
                not isinstance(column, dict)
                or set(column) != {"field", "label"}
                or any(
                    not isinstance(column[k], str) or not column[k].strip()
                    for k in column
                )
            ):
                raise ValueError(
                    "Table fields/columns require nonempty field and label strings"
                )
            if column["field"] in selected:
                raise ValueError("Table fields/columns must be distinct")
            selected.add(column["field"])


def cell(value):
    # No HTML or second template evaluation. Preserve strings literally.
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def render_tables(specs, views):
    tables = []
    for spec in specs:
        view = views[spec["target"]]
        if "fields" in spec:
            columns = ["Field", "Value"]
            rows = [
                [field["label"], cell(view[field["field"]])] for field in spec["fields"]
            ]
        else:
            columns = [c["label"] for c in spec["columns"]]
            source = view[spec["rows"]]
            if not isinstance(source, (list, tuple)):
                raise ValueError(
                    f"Observation table {spec['name']!r} requires a sequence of rows"
                )
            rows = [
                [
                    cell(row if c["field"] == "." else row[c["field"]])
                    for c in spec["columns"]
                ]
                for row in source
            ]
        tables.append(
            {
                "name": spec["name"],
                "title": spec["title"],
                "columns": columns,
                "rows": rows,
                "empty_text": spec.get("empty_text", "No entries"),
                "announce_new_rows": spec.get("announce_new_rows", False),
                "collapsed": spec.get("collapsed", False),
            }
        )
    return tables


def tables_text(tables):
    """The same displayed cells, serialized for model calls and saved recall."""
    return "\n\n".join(
        t["title"]
        + "\n"
        + " | ".join(t["columns"])
        + "\n"
        + (
            "\n".join(" | ".join(row) for row in t["rows"])
            if t["rows"]
            else t["empty_text"]
        )
        for t in tables
    )


def validate_table_reads(tables, reads):
    """Reject fields outside the declared participant view before a run."""
    for spec in tables:
        matching = [read for read in reads if read.target == spec["target"]]
        if len(matching) != 1:
            raise ValueError("Table target must name one unambiguous state read")
        available = matching[0].definition.machines[spec["target"]].view
        selected = (
            [x["field"] for x in spec["fields"]] if "fields" in spec else [spec["rows"]]
        )
        if any(name not in available for name in selected):
            raise ValueError(
                f"Table {spec['name']!r} references a field outside its participant view"
            )


def validate_view_tables(step):
    if "live_observation" in step.metadata:
        raise ValueError(
            "Use observation tables for live steps; do not mix frozen and live tables"
        )
    tables = step.metadata["view_tables"]
    validate_tables(tables, [r.target for r in step.reads])
    validate_table_reads(tables, step.reads)
