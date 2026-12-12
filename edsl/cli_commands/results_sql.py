"""Run a read-only analysis against a saved Results object."""

import csv
import re
import sqlite3
from contextlib import closing
from difflib import get_close_matches
from pathlib import Path

import click

from .results_csv import write_csv
from .results_pairs import add_pairs
from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    output,
    read_package_manifest,
    read_serialized_object,
)


# SQLite quotes/comments that can contain a literal double quote. On Python
# 3.10/3.11 there is no Connection.setconfig to turn off legacy DQS handling.
_SQL_TOKENS = re.compile(
    r"""--[^\n]*|/\*[\s\S]*?(?:\*/|$)|'(?:''|[^'])*'|`(?:``|[^`])*`|\[[^\]]*\]"""
    r'|"(?:""|[^"])*"'
)


def _check_quoted_columns(database, statement):
    if '"' not in statement:
        return
    if hasattr(sqlite3, "SQLITE_DBCONFIG_DQS_DML"):
        database.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)
        return

    identifiers = {}

    def strict_identifier(match):
        token = match[0]
        if token.startswith(("--", "/*")):
            return " "
        if token.startswith('"'):
            name = token[1:-1].replace('""', '"')
            identifiers[token] = name
            return "`" + name.replace("`", "``") + "`"
        return token

    def compile_only(sql):
        sql = sql.lstrip(" \t\r\n\f;\ufeff")
        if not re.match(r"EXPLAIN\b", sql, re.IGNORECASE):
            sql = "EXPLAIN " + sql
        database.execute(sql)

    strict_sql = _SQL_TOKENS.sub(strict_identifier, statement)
    if not identifiers:
        return
    try:
        compile_only(strict_sql)
    except sqlite3.OperationalError as exc:
        if not str(exc).startswith("no such column: ") or '"' not in str(exc):
            raise
        # An outer query may refer to an implicit header like [count("id")].
        # Requoting the inner expression changes that header in the probe.
        # Check each spelling in isolation against the original query scopes.
        # Two occurrences of the same name may belong to different query scopes.
        for occurrence in _SQL_TOKENS.finditer(statement):
            spelling = occurrence[0]
            if spelling not in identifiers:
                continue
            name = identifiers[spelling]
            def check_one(match):
                token = match[0]
                return strict_identifier(match) if match.start() == occurrence.start() or token.startswith(("--", "/*")) else token

            try:
                compile_only(_SQL_TOKENS.sub(check_one, statement))
            except sqlite3.OperationalError as probe_error:
                missing = str(probe_error).removeprefix("no such column: ")
                if missing == name or missing.endswith("." + name):
                    raise
    # The caller executes the original query, preserving expression headers.



def _read_only(action, arg1, arg2, database, source):
    allowed = (
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
        sqlite3.SQLITE_RECURSIVE,
    )
    return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY


def _add_results_table(database, name, results, selected=(), exposure=()):
    from edsl.dataset.dataset_operations_mixin import _add_sqlite_table

    dataset = results.select(*selected)
    columns, rows = dataset.make_tabular(remove_prefix=False)
    if exposure:
        from edsl.results.completion_summary import _answer_present
        from edsl.results.exposure_order import recorded_exposure

        from .results_outcomes import recorded_questions

        questions = tuple(dict.fromkeys(exposure))
        known = recorded_questions(results)
        if missing := set(questions).difference(known):
            raise ValueError(f"Unknown exposure questions: {sorted(missing)}. Available: {sorted(known)}.")
        columns = [*columns, *(f"{field}.{q}" for q in questions for field in ("presented", "has_answer"))]

        def expanded_rows(source_rows):
            for cells, result in zip(source_rows, results, strict=True):
                extra = []
                for q in questions:
                    extra.append(recorded_exposure(result, q)["presented"])
                    extra.append(_answer_present((result.get("answer") or {}).get(q)))
                yield [*cells, *extra]

        rows = expanded_rows(rows)
    _add_sqlite_table(database, name, columns, rows)
    return columns


def _add_named_table(database, name, path, selected=(), exposure=()):
    if path.suffix.lower() in {".jsonl", ".ndjson"}:
        if selected:
            raise ValueError("--column selects fields on a Results file. Select JSON properties in the query.")
        if exposure:
            raise ValueError("--exposure reads a Results file. The primary table is JSON Lines.")
        return _add_jsonl_table(database, name, path)

    if path.suffix.lower() == ".csv":
        if selected:
            raise ValueError("--column selects fields on a Results file. Select CSV fields in the query.")
        if exposure:
            raise ValueError("--exposure reads a Results file. The primary table is a CSV.")
        return _add_csv_table(database, name, path)

    from edsl import AgentList, Results, ScenarioList
    from edsl.dataset.dataset_operations_mixin import _add_sqlite_table

    package = path.is_dir() or path.suffix == ".ep"
    data = read_package_manifest(path) if package else read_serialized_object(path)
    kind = data.get("edsl_class_name") or data.get("object_type")
    if kind is None:
        # to_dict(add_edsl_version=False) omits the class marker.
        if "data" in data or package:
            kind = "Results"
        elif "agent_list" in data:
            kind = "AgentList"
        elif "scenarios" in data:
            kind = "ScenarioList"
    classes = {"Results": Results, "AgentList": AgentList, "ScenarioList": ScenarioList}
    if kind not in classes:
        raise ValueError(f"Table {name!r}: expected Results, AgentList, ScenarioList, CSV or JSON Lines. Found {kind!r}.")
    cls = classes[kind]
    obj = cls.git.load(path, sync_coop=False) if package else cls.from_dict(data)
    if isinstance(obj, Results):
        return _add_results_table(database, name, obj, selected, exposure)
    if selected:
        raise ValueError(f"--column selects fields on a Results file. Select {kind} fields in the query.")
    if exposure:
        raise ValueError(f"--exposure reads a Results file. The primary table is a {kind}.")

    if isinstance(obj, AgentList):
        records = [
            {"name": agent.name, **{f"traits.{key}": value for key, value in agent.traits.items()}}
            for agent in obj
        ]
        columns = {"name": None}
    else:
        records = obj
        columns = {}
    for record in records:
        columns.update(dict.fromkeys(record))
    if not columns:
        columns.update(dict.fromkeys(obj.codebook or {}))
    if not columns:
        raise ValueError(f"Table {name!r}: the ScenarioList has no fields to use as SQLite columns.")
    fields = list(columns)
    rows = ([record.get(key) for key in fields] for record in records)
    try:
        _add_sqlite_table(database, name, fields, rows)
    except sqlite3.OperationalError as exc:
        raise ValueError(f"Table {name!r}: {exc}") from exc
    return fields


def _add_csv_table(database, name, path):
    from edsl.dataset.dataset_operations_mixin import _add_sqlite_table

    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            headers = next(reader, [])
            if not headers or any(not col.strip() for col in headers):
                raise ValueError("CSV requires a nonblank header for every column.")
            if len({col.casefold() for col in headers}) != len(headers):
                raise ValueError("CSV column names must be unique.")

            def records():
                for number, row in enumerate(reader, 1):
                    if not row:
                        continue
                    if len(row) != len(headers):
                        raise ValueError(
                            f"CSV data record {number} (ending on line {reader.line_num}) "
                            f"has {len(row)} fields; expected {len(headers)}."
                        )
                    yield row

            _add_sqlite_table(database, name, headers, records())
            return headers
    except (csv.Error, ValueError, OSError, sqlite3.Error) as exc:
        raise ValueError(f"Cannot load {path} as table {name!r}: {exc}") from exc


def _sql_identifier(name):
    return '"' + name.replace('"', '""') + '"'


def _add_jsonl_table(database, name, path):
    """Stream one JSON object per row into a stable, possibly empty record column."""
    table = _sql_identifier(name)
    # Validate with the same SQLite JSON functions the analysis will use.
    database.execute(
        f"CREATE TABLE {table} (record TEXT NOT NULL CHECK "
        "(CASE WHEN json_valid(record) THEN json_type(record) = 'object' ELSE 0 END))"
    )
    insert = f"INSERT INTO {table} VALUES (?)"
    with path.open(encoding="utf-8-sig") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                database.execute(insert, (line.strip(),))
            except sqlite3.IntegrityError as exc:
                raise ValueError(
                    f"Cannot load {path} as table {name!r}: expected one JSON object on line {number}."
                ) from exc
    return ["record"]


def _column_hint(missing, columns_by_table):
    if not missing:
        return "For empty text use two single quotes (''). Double quotes denote a column. Use --query-file to preserve SQL quotes."
    if missing.casefold() == "rowid":
        return "Select rowid AS source_row from the input table and carry source_row through each CTE or subquery."

    qualifier, dot, suffix = missing.partition(".")
    source = next((t for t in columns_by_table if t.lower() == qualifier.lower()), None)
    if source and dot:
        columns = columns_by_table[source]
        by_name = {c.lower(): c for c in columns}
        # A CSV may use the bare header where Results uses a namespace prefix.
        for candidate in (suffix, suffix.rsplit(".", 1)[-1]):
            field = by_name.get(candidate.lower())
            if field is not None:
                expression = _sql_identifier(source) + "." + _sql_identifier(field)
                return f"The loaded table {source!r} has column {field!r}. Use {expression} when referring to that input."
        matches = get_close_matches(suffix, columns, n=3, cutoff=0.65)
        fields = ", ".join(_sql_identifier(c) for c in (matches or columns[:5]))
        return f"Check the column on the loaded table {source!r}. Its fields include {fields}."

    available = {field for fields in columns_by_table.values() for field in fields}
    for candidate in (missing, suffix):
        if "." in candidate and candidate in available:
            identifier = _sql_identifier(candidate)
            if candidate == missing:
                hint = f"Use {identifier} to quote the entire loaded column name, including its dot."
                if re.fullmatch(r"[\w.]+", candidate):
                    hint += f" In a double-quoted shell argument use [{candidate}]."
                return hint
            owners = ", ".join(repr(t) for t, fields in columns_by_table.items() if candidate in fields)
            return (
                f"The column {candidate!r} is present in {owners}. If {qualifier!r} aliases "
                f"one of those inputs, use {_sql_identifier(qualifier)}.{identifier}."
            )

    suggestion = (
        "Use --describe with the same inputs to check stored field names. "
        "Use single quotes for text literals."
    )
    matches = get_close_matches(missing, available, n=3, cutoff=0.65)
    if matches:
        suggestion += " Similar loaded columns: " + ", ".join(_sql_identifier(name) for name in matches) + "."
    return suggestion


@click.command(
    "sql",
    short_help="Expand checkbox or matrix answers and join Results, rosters, scenarios, CSVs or JSON Lines using SQLite.",
)
@click.argument("file_path", type=click.Path(exists=True, path_type=Path), required=False)
@click.option(
    "--as",
    "primary_name",
    help="Name the positional input table (default: self).",
)
@click.option(
    "--table",
    "tables",
    type=(str, click.Path(exists=True, path_type=Path)),
    multiple=True,
    metavar="NAME FILE",
    help="Add an AgentList, ScenarioList, Results, UTF-8 CSV or JSON Lines (.jsonl/.ndjson) as a named table. Repeat for additional inputs. Use json_extract(record, ...) for JSON fields.",
)
@click.option("--exposure", multiple=True, metavar="QUESTION", help="Add presented.QUESTION (1/0/NULL) and has_answer.QUESTION (1/0) to the primary table. Repeat for more questions.")
@click.option("--pair", metavar="ANSWER", help="Compare two models' answers for the same keys. Supply a qualified answer field and repeat --on for the matching fields.")
@click.option("--across", help="Text column identifying the sides of the comparison (default: model.model).")
@click.option("--levels", nargs=2, metavar="LEFT RIGHT", help="Choose the two levels explicitly. By default use the two stored levels in lexical order.")
@click.option("--on", "pair_keys", multiple=True, help="Pairing field such as agent.id, scenario.id or iteration.iteration. Repeat for composite keys.")
@click.option("--describe", is_flag=True, help="List loaded table names, columns and row counts without a query.")
@click.option("--query", help="A SQLite SELECT or WITH query on the loaded tables.")
@click.option(
    "--query-file",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Read the query from a UTF-8 SQL file.",
)
@click.option(
    "--column",
    multiple=True,
    help="Load only these columns from the primary Results table. Repeat for additional columns.",
)
@click.option(
    "--output",
    "-o",
    "output_path",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write every query row to a CSV file.",
)
@click.option(
    "--preview-rows",
    type=click.IntRange(min=0),
    help="Return the first N rows as JSON. With --output, preview N CSV rows while saving all rows. Zero shows no rows.",
)
@click.option(
    "--limit",
    type=click.IntRange(min=1),
    help="Maximum preview rows (default 20). For a CSV subset use LIMIT in the query.",
)
@click.option(
    "--all-rows",
    is_flag=True,
    help="Return every query row as JSON for scripts. For large results, stream to CSV with --output instead.",
)
@click.option("--count-by", metavar="HEADER", help="Count exported CSV rows by an output header or SQL alias (top 20 in receipt).")
def results_sql(
    file_path, primary_name, tables, query, query_file, column, output_path, limit,
    pair, pair_keys, across, levels, exposure, describe, count_by, preview_rows, all_rows,
):
    """Query saved EDSL tables, CSV or JSON Lines files locally using SQLite.

    An unnamed positional input is self by default. Use --as spring to run an
    existing query that calls it spring. For another wave or recruitment roster,
    use --table followup after.ep --table roster roster.csv and JOIN by ID.
    You can also name every input with --table, including the first one.
    For example, ep results sql --table spring before.ep --table fall after.ep
    --query-file compare.sql -o changes.csv uses the table names in the SQL file.
    A saved AgentList exposes name and [traits.FIELD] columns. A ScenarioList
    exposes its stored field names. Missing fields are NULL. Rows retain input
    order (ORDER BY rowid). Use --describe to list the columns of every input.
    Results keep native types. CSV cells are text, including leading zeros and
    empty strings. Cast numeric measures in your query when needed.
    Each JSON Lines object is one row with a JSON column named record. For
    --table events events.jsonl, json_extract(events.record, '$.response_uuid')
    joins to self.[agent.response_uuid]. Missing properties return SQL NULL.

    To count answers only among people shown a question, use --exposure NAME
    and the fields [presented.NAME] and [has_answer.NAME]. Unknown display
    is SQL NULL. A shown blank has presented=1 and has_answer=0.

    JSON previews default to 20 rows. Check data.truncated before computing
    from a preview. Use --all-rows for complete JSON in a script.
    Without --output, --preview-rows N limits the JSON rows like --limit N.
    To save a report and see its first five rows in the same receipt, use
    --output report.csv --preview-rows 5. Preview cells contain CSV text,
    including an empty string for SQL NULL. Use ORDER BY for repeatable order.

    Use brackets or double quotes around column names, and single quotes for text.
    A missing quoted column is an error.
    To see available fields, use ep results columns --file RESULTS.ep.
    Pass --count-by HEADER with -o report.csv to include group totals.
    Use AS to name calculated columns in the exported report. List answers are
    JSON arrays. For individual choices join json_each([answer.choices]); its
    key is the zero-based position and its value is the choice. For a matrix
    answer, json_each returns the row label as key and its rating as value.
    To keep selected items that have no rating, start with the checkbox list
    and left join the matrix by label within the same response:

    \b
    SELECT r.[agent.id] AS ID, item.value AS Item, score.value AS Rating
    FROM self AS r
    JOIN json_each(r.[answer.items]) AS item
    LEFT JOIN json_each(r.[answer.scores]) AS score ON score.key = item.value

    Save the SELECT in a file and use --query-file report.sql -o report.csv
    to repeat the export on another Results package.

    When counting nonblank comments, SQLite's one-argument trim removes only
    ordinary spaces. To exclude empty replies, tabs, and line breaks, use
    WHERE trim([answer.comment], char(9,10,11,12,13,32)) <> ''. NULL also
    falls out of this filter. Keep site and respondent identifiers as recorded.

    Compare answers for matched participants, conditions and simulation tries:

    \b
    ep results sql pilot.ep --pair answer.choice --on agent.id --on scenario.offer --on iteration.iteration --query 'SELECT * FROM pairs WHERE left_value <> right_value' -o changes.csv

    The pairs table contains the --on fields, left_rows, right_rows, left_value
    and right_value. Include subgroup fields among the keys when needed. Check
    the pairing summary for excluded pairs. The default query previews pairs.
    """
    inputs = list(tables)
    if file_path is not None:
        primary_name = "self" if primary_name is None else primary_name
        inputs.insert(0, (primary_name, file_path))
    elif primary_name is not None or column or pair:
        error("USAGE_ERROR", "Supply a positional file when using --as, --column, or --pair.", exit_code=EXIT_USAGE)
    if not inputs:
        error("USAGE_ERROR", "Provide a file or at least one --table NAME FILE.", exit_code=EXIT_USAGE)
    if all_rows and (describe or output_path or limit is not None or preview_rows is not None):
        error(
            "USAGE_ERROR",
            "Use --all-rows without --describe, --output, --limit or --preview-rows.",
            exit_code=EXIT_USAGE,
        )
    if describe and any(value is not None for value in (query, query_file, output_path, limit, preview_rows)):
        error("USAGE_ERROR", "Use --describe without a query, output, or preview limit.", exit_code=EXIT_USAGE)
    if pair and not describe and not query_file and query is None:
        query = "SELECT * FROM pairs"
    if (pair_keys or levels or across) and not pair:
        error("USAGE_ERROR", "Supply --pair ANSWER when using pairing options.", exit_code=EXIT_USAGE)
    if not describe and (query is None) == (query_file is None):
        error(
            "USAGE_ERROR",
            "Supply exactly one of --query or --query-file.",
            exit_code=EXIT_USAGE,
        )
    if count_by is not None and not output_path:
        error("USAGE_ERROR", "--count-by requires --output FILE.csv.", exit_code=EXIT_USAGE)

    if preview_rows is not None and not output_path:
        if limit is not None:
            error("USAGE_ERROR", "Choose either --preview-rows or --limit.", exit_code=EXIT_USAGE)
        limit = preview_rows
    if output_path and limit is not None:
        error(
            "USAGE_ERROR",
            "Use LIMIT inside the SQL to restrict a CSV export. Use --preview-rows to preview a full export.",
            exit_code=EXIT_USAGE,
        )
    names = set()
    for name, path in inputs:
        if pair and name.casefold() == "pairs":
            error("USAGE_ERROR", "The name 'pairs' is reserved when using --pair.", exit_code=EXIT_USAGE)
        if (
            not name.isidentifier()
            or name.casefold() in names
            or name.casefold().startswith("sqlite_")
        ):
            error(
                "USAGE_ERROR",
                f"Invalid or duplicate table name {name!r}.",
                suggestion="Use distinct table names, starting with a letter or underscore. The sqlite_ prefix is reserved.",
                exit_code=EXIT_USAGE,
            )
        names.add(name.casefold())
    if output_path:
        target = output_path.resolve()
        sources = [path.resolve() for _, path in inputs]
        if (
            target.suffix.lower() != ".csv"
            or (query_file and target == query_file.resolve())
            or any(target == source or source in target.parents for source in sources)
        ):
            error(
                "USAGE_ERROR",
                "Choose a separate .csv output outside the input package.",
                exit_code=EXIT_USAGE,
            )
    columns_by_table = {}
    try:
        statement = query_file.read_text(encoding="utf-8-sig") if query_file else query
        with closing(sqlite3.connect(":memory:")) as database:
            for name, path in inputs:
                primary = name == primary_name
                columns_by_table[name] = _add_named_table(
                    database, name, path, column if primary else (), exposure if primary else ()
                )
            if pair:
                columns_by_table["pairs"], pairing = add_pairs(
                    database, primary_name, columns_by_table[primary_name],
                    across or "model.model", levels, pair, pair_keys,
                )
            if describe:
                schema = {}
                for name, fields in columns_by_table.items():
                    count, = database.execute(f"SELECT COUNT(*) FROM {_sql_identifier(name)}").fetchone()
                    schema[name] = {"columns": fields, "row_count": count}
                output({"tables": schema})
                return
            # SQLite connects JSON virtual tables lazily and reads their schema.
            # Initialize the available modules before making the connection read-only.
            for module, in database.execute("SELECT name FROM pragma_module_list WHERE name IN ('json_each','json_tree')"):
                database.execute(f"SELECT * FROM {module}('[]') LIMIT 0")
            database.set_authorizer(_read_only)
            _check_quoted_columns(database, statement)
            cursor = database.execute(statement)
            if cursor.description is None:
                raise ValueError("The query must return a table.")
            names = [item[0] for item in cursor.description]
            if len(set(names)) != len(names):
                raise ValueError("Use unique AS aliases for duplicate output columns.")
            if output_path:
                receipt = write_csv(output_path, names, cursor, count_by, preview_rows=preview_rows)
                data = {"columns": names, "path": str(output_path), **receipt}
            else:
                limit = 20 if limit is None else limit
                rows = [dict(zip(names, row)) for row in (cursor if all_rows else cursor.fetchmany(limit + 1))]
                truncated = not all_rows and len(rows) > limit
                if truncated:
                    rows.pop()
                data = {"columns": names, "rows": rows, "truncated": truncated}
        if pair:
            data["pairing"] = pairing
        warnings = []
        if data.get("truncated"):
            warnings.append(
                f"Only the first {len(data['rows'])} rows are shown. "
                "Use --all-rows for complete JSON or --output report.csv to save the full query."
            )
        output(data, warnings=warnings)
    except sqlite3.Error as exc:
        suggestion = "Use a read-only query. Run --describe with the same inputs to check available tables and fields."
        if str(exc).startswith("no such column: "):
            missing = str(exc).removeprefix("no such column: ")
            if missing.endswith(' - should this be a string literal in single-quotes?'):
                missing = missing.split(' - should this be a string literal in single-quotes?')[0]
                missing = missing.removeprefix('"').removesuffix('"').replace('""', '"')
            suggestion = _column_hint(missing, columns_by_table)
            json_tables = [name for name, path in inputs if path.suffix.lower() in {".jsonl", ".ndjson"}]
            if json_tables:
                field = missing.rsplit(".", 1)[-1]
                key = field if re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", field) else "field"
                suggestion += (
                    f" JSON Lines inputs ({', '.join(json_tables)}) expose one column, record."
                    f" For JSON properties use json_extract(table_alias.record, '$.{key}')."
                )
        elif str(exc).startswith("no such table: "):
            missing = str(exc).removeprefix("no such table: ")
            loaded = ", ".join(repr(name) for name in columns_by_table)
            suggestion = f"Loaded tables: {loaded}. Match the table names used by the query with --table NAME FILE."
            if missing.isidentifier() and not missing.casefold().startswith("sqlite_"):
                suggestion += f" Use --table {missing} FILE for the input that contains its rows."
                if file_path is not None:
                    suggestion += f" If that input is the positional file, use --as {missing}."
        elif "ORDER BY term does not match any column in the result set" in str(exc):
            suggestion = (
                "After UNION, INTERSECT or EXCEPT, sort by a result column. "
                "For a custom sorting expression, wrap the combined query: "
                "SELECT * FROM ( ... ) AS report ORDER BY expression."
            )
        error(
            "VALIDATION_ERROR",
            str(exc),
            suggestion=suggestion,
            exit_code=EXIT_VALIDATION,
        )
    except OSError as exc:
        error("IO_ERROR", str(exc), exit_code=EXIT_ERROR)
    except Exception as exc:
        error(
            "VALIDATION_ERROR",
            str(exc),
            suggestion="Use --describe with the same inputs to check table and column names.",
            exit_code=EXIT_VALIDATION,
        )
