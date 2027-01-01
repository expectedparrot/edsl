"""Export Results as an interview table and one child table per observed list path."""

from __future__ import annotations

import json
import math
import os
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .relational_views import Analysis


DEFAULT_GROUPS = ("agent", "scenario", "model", "iteration", "answer")


def _quote(name):
    return '"' + name.replace('"', '""') + '"'


def _unique(name, used):
    """SQL names are case insensitive and different paths can render identically."""
    candidate = name
    n = 1
    while candidate.casefold() in used:
        n += 1
        candidate = f"{name}_{n}"
    used.add(candidate.casefold())
    return candidate


def _storage_type(values):
    """Use a common native type when lossless, otherwise encode each cell as JSON."""
    types = set()
    large_integer = False
    for value in values:
        if value is None:
            continue
        if isinstance(value, int):
            if not -(2**63) <= value < 2**63:
                return "JSON"
            large_integer |= abs(value) > 2**53
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("Non-finite numbers cannot be exported losslessly.")
        types.add(type(value))
    if not types or types == {str}:
        return "VARCHAR"
    if types == {bool}:
        return "BOOLEAN"
    if types == {int}:
        return "BIGINT"
    if types <= {int, float} and not large_integer:
        return "DOUBLE"
    return "JSON"


def _bind(value, kind):
    if value is None or kind != "JSON":
        return value
    return json.dumps(value, ensure_ascii=False, allow_nan=False, default=str)


class _Table:
    def __init__(self):
        self.rows = []
        self.fields = {}
        self.children = {}

    def add_row(self, record, parent_id=None, index=None):
        row_id = len(self.rows) + 1
        row = {}
        self.rows.append((parent_id, index, row))
        for name, value in record.items():
            self._add_field(row, row_id, (name,), value)

    def _add_field(self, row, row_id, path, value):
        # Retain the source cell too. [] and NULL both have zero children.
        self.fields.setdefault(path, None)
        if isinstance(value, Mapping):
            value = dict(value)
            for key, member in value.items():
                self._add_field(row, row_id, (*path, str(key)), member)
        elif isinstance(value, (list, tuple)):
            if path not in self.children:
                self.children[path] = _Table()
            child = self.children[path]
            child.fields.setdefault(("value",), None)
            for index, item in enumerate(value):
                child.add_row({"value": item}, row_id, index)
        row[path] = value

    def write(self, db, name, counts, used_names, parent=None, links=None):
        definitions = ["_id BIGINT NOT NULL PRIMARY KEY"]
        if parent:
            definitions.extend(
                [
                    f"_parent_id BIGINT NOT NULL REFERENCES {_quote(parent)}(_id)",
                    "_index BIGINT NOT NULL",
                ]
            )
        links = links or {}
        for field, (kind, table) in links.items():
            definitions.append(f"{field} {kind} NOT NULL REFERENCES {table}({field})")
        used_fields = {"_id", "_parent_id", "_index", *links}
        kinds = {}
        for path in self.fields:
            if len(path) == 1 and path[0] in links:
                continue
            field = _unique(".".join(path), used_fields)
            kind = _storage_type(row.get(path) for _, _, row in self.rows)
            kinds[path] = kind
            # A JSON declaration in SQLite gives numeric affinity to big integers.
            sql_type = "VARCHAR" if kind == "JSON" else kind
            definitions.append(f"{_quote(field)} {sql_type}")
        placeholders = ", ".join("?" for _ in definitions)
        if parent:
            definitions.append("UNIQUE (_parent_id, _index)")
        db.execute(f"CREATE TABLE {_quote(name)} ({', '.join(definitions)})")

        def records():
            for row_id, (parent_id, index, row) in enumerate(self.rows, 1):
                ids = (row_id, parent_id, index) if parent else (row_id,)
                ids += tuple(row[(field,)] for field in links)
                yield ids + tuple(_bind(row.get(k), t) for k, t in kinds.items())

        if self.rows:
            db.executemany(
                f"INSERT INTO {_quote(name)} VALUES ({placeholders})", records()
            )
        counts[name] = len(self.rows)
        for path, child in self.children.items():
            # Omit the synthetic "value" segment in a list of records.
            parts = (name, *(path[1:] or ("items",))) if parent else path
            child_name = _unique("__".join(parts).replace(".", "__"), used_names)
            child.write(db, child_name, counts, used_names, parent=name)


def _records(source, rows, columns, root):
    if columns and source:
        from .results_selector import Selector

        selector = Selector.from_cache_manager(
            source._cache_manager, row_cache=rows._cache_manager
        )
        dataset = selector.select(*columns)
        if not rows:
            for key in dataset.keys():
                root.fields.setdefault((key,), None)
        selected = {
            key.removeprefix("answer.")
            for key in dataset.keys()
            if key.startswith("answer.")
        }
        return dataset.iter_dicts(remove_prefix=False), selected
    records = (
        {
            f"{group}.{key}": value
            for group in DEFAULT_GROUPS
            for key, value in result.sub_dicts[group].items()
        }
        for result in rows
    )
    return records, set() if columns else None


def populate_database(db, results, *, columns=(), extra_fields=None, subset=None):
    """Build the same tables and views for queries, inspection and export."""
    from .results import Results

    if subset is not None and isinstance(results, Mapping):
        raise ValueError("A row subset requires a single Results source.")
    sets = results if isinstance(results, Mapping) else {"results": results}
    if not sets:
        raise ValueError("Supply at least one named Results object.")
    if isinstance(columns, str):
        columns = [columns]
    root = _Table()
    analysis = Analysis()
    links = {}
    if not columns or len(sets) > 1:
        links["result_set_id"] = ("VARCHAR", "result_sets")
    if not columns:
        links.update(
            {
                f"{name}_id": ("BIGINT", f"{name}s")
                for name in ("agent", "model", "scenario")
            }
        )
    for key, source in sets.items():
        if (
            not isinstance(key, str)
            or not key.strip()
            or not isinstance(source, Results)
        ):
            raise ValueError("Use a nonblank string name for each Results object.")
        if not source.completed:
            raise ValueError(f"Results {key!r} is still running.")
        rows = source if subset is None else subset
        analysis.dimensions.add_set(key, source, len(rows), not columns)
        # Unlinked history entries may belong to excluded interviews.
        if not columns and subset is None:
            analysis.execution.history(key, source)
        records, selected = _records(source, rows, columns, root)
        survey = {q.question_name: q for q in getattr(source.survey, "questions", ())}
        for result, record in zip(rows, records, strict=True):
            if extra_fields:
                record.update(extra_fields(result))
            if links:
                record["result_set_id"] = key
            if not columns:
                record.update(analysis.dimensions.interview(key, result))
            root.add_row(record)
            analysis.add(len(root.rows), key, result, survey, selected, record)

    counts = {}
    if isinstance(db, sqlite3.Connection):
        db.execute("PRAGMA foreign_keys = ON")
    db.execute("BEGIN TRANSACTION")
    analysis.dimensions.write(db, counts)
    root.write(db, "interviews", counts, {"interviews"}, links=links)
    analysis.write(db, counts)
    db.commit()
    return counts


def export_database(results, filename, *, columns=(), format=None, subset=None):
    path = Path(filename)
    engine = format or path.suffix.lower().lstrip(".")
    if engine not in {"sqlite", "duckdb"}:
        raise ValueError("Choose a .sqlite or .duckdb filename or specify format.")
    if path.exists():
        raise FileExistsError(f"Choose a new database path. {path} already exists.")
    if engine == "duckdb":
        import duckdb

        connect = duckdb.connect
    else:
        connect = sqlite3.connect

    path.parent.mkdir(parents=True, exist_ok=True)
    # Build privately and publish only a complete, closed database. Linking
    # also refuses to replace a destination created during the export.
    with TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / "results.db"
        with closing(connect(str(temporary))) as db:
            counts = populate_database(db, results, columns=columns, subset=subset)
        temporary.chmod(0o600)
        os.link(temporary, path)
    return counts


_EXAMPLES = {
    "question_inventory": (
        "SELECT q.result_set_id, q.question_name, q.question_type, COUNT(*) AS records "
        "FROM responses r JOIN questions q USING (question_id) "
        "GROUP BY 1, 2, 3 ORDER BY 1, 2, 3"
    ),
    "first_choices": (
        "SELECT result_set_id, question_name, option, COUNT(*) AS first_place "
        "FROM rankings WHERE rank = 1 GROUP BY 1, 2, 3 "
        "ORDER BY result_set_id, question_name, first_place DESC, option"
    ),
    "selected_options": (
        "SELECT result_set_id, question_name, option, COUNT(DISTINCT interview_id) AS interviews "
        "FROM selections GROUP BY 1, 2, 3 ORDER BY 1, 2, 3"
    ),
    "mean_allocations": (
        "SELECT result_set_id, question_name, question_type, option, AVG(allocation) AS mean_allocation "
        "FROM allocations GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4"
    ),
    "matrix_choices": (
        "SELECT result_set_id, question_name, item, column_name, field_name, choice, COUNT(*) AS n "
        "FROM matrix_responses GROUP BY 1, 2, 3, 4, 5, 6 ORDER BY 1, 2, 3, 4, 5, 6"
    ),
    "inference_costs": (
        "SELECT result_set_id, model, question_type, cache_status, COUNT(*) AS records, "
        "COUNT(cost_usd) AS priced, SUM(cost_usd) AS recorded_usd "
        "FROM inference_calls GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4"
    ),
    "conversation": (
        "SELECT result_set_id, interview_id, question_name, turn, speaker, text "
        "FROM interview_turns ORDER BY interview_id, question_name, turn LIMIT 20"
    ),
}


def _foreign_keys(db, name):
    keys = {}
    for key, _, target, source, dest, *_ in db.execute(
        f"PRAGMA foreign_key_list({_quote(name)})"
    ):
        group = keys.setdefault(
            key, {"columns": [], "references": target, "referenced_columns": []}
        )
        group["columns"].append(source)
        group["referenced_columns"].append(dest)
    return list(keys.values())


def _sqlite_schema(db):
    for kind, name in db.execute(
        "SELECT type, name FROM (SELECT type, name FROM sqlite_master "
        "UNION ALL SELECT type, name FROM sqlite_temp_master) "
        "WHERE type IN ('table', 'view') AND name NOT GLOB 'sqlite_*' ORDER BY name"
    ):
        info = db.execute(f"PRAGMA table_info({_quote(name)})").fetchall()
        fields = {row[1]: row[2] or None for row in info}
        primary = [row[1] for row in sorted(info, key=lambda row: row[5]) if row[5]]
        yield kind, name, fields, primary, _foreign_keys(db, name)


def _duckdb_schema(db):
    keys = {}
    for name, kind, columns, target, dest in db.execute(
        "SELECT table_name, constraint_type, constraint_column_names, referenced_table, "
        "referenced_column_names FROM duckdb_constraints() WHERE schema_name = 'main'"
    ).fetchall():
        primary, foreign = keys.setdefault(name, ([], []))
        if kind == "PRIMARY KEY":
            primary.extend(columns)
        elif kind == "FOREIGN KEY":
            foreign.append(
                {"columns": columns, "references": target, "referenced_columns": dest}
            )
    relations = {}
    for kind, name, column, dtype in db.execute(
        "SELECT t.table_type, t.table_name, c.column_name, c.data_type "
        "FROM information_schema.tables t JOIN information_schema.columns c "
        "USING (table_catalog, table_schema, table_name) WHERE t.table_schema = 'main' "
        "ORDER BY t.table_name, c.ordinal_position"
    ).fetchall():
        relations.setdefault((kind.lower(), name), {})[column] = dtype
    for (kind, name), fields in relations.items():
        yield kind, name, fields, *keys.get(name, ([], []))


def describe_database(db):
    """Read the live schema, including nested tables and composite keys."""
    from .relational_views import VIEWS, VIEW_NAMES

    schema = {"tables": {}, "views": {}, "examples": dict(_EXAMPLES)}
    inspect = _sqlite_schema if isinstance(db, sqlite3.Connection) else _duckdb_schema
    for kind, name, fields, primary, foreign in inspect(db):
        (count,) = db.execute(f"SELECT COUNT(*) FROM {_quote(name)}").fetchone()
        entry = {
            "columns": list(fields),
            "column_types": fields,
            "row_count": count,
        }
        if kind == "view":
            if name in VIEWS:
                entry["question_types"] = list(VIEWS[name][2])
            if name in VIEW_NAMES:
                entry["joins"] = {
                    "result_set_id": "result_sets.result_set_id",
                    "interview_id": "interviews._id",
                    "question_id": "questions.question_id",
                }
            if name == "inference_calls":
                entry["joins"]["model_id"] = "models.model_id"
            schema["views"][name] = entry
        else:
            entry["primary_key"] = primary
            entry["foreign_keys"] = foreign
            schema["tables"][name] = entry
            for key in entry["foreign_keys"]:
                if key["columns"] == ["_parent_id"]:
                    parent = _quote(key["references"])
                    entry["example_query"] = (
                        f"SELECT p._id AS parent_id, c._index, c.value FROM {parent} p "
                        f"JOIN {_quote(name)} c ON c._parent_id = p._id ORDER BY p._id, c._index LIMIT 20"
                    )
    return schema
