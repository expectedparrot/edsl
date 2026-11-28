"""Run a read-only analysis against a saved Results object."""

import csv
import sqlite3
from contextlib import closing
from pathlib import Path

import click

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    load_results_object,
    output,
    private_output,
)


def _read_only(action, arg1, arg2, database, source):
    allowed = (
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
        sqlite3.SQLITE_RECURSIVE,
    )
    return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY


def _add_results_table(database, name, path, selected=()):
    from edsl.dataset.dataset_operations_mixin import _add_sqlite_table

    dataset = load_results_object(str(path)).select(*selected)
    columns, rows = dataset.make_tabular(remove_prefix=False)
    _add_sqlite_table(database, name, columns, rows)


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
    except (csv.Error, ValueError, OSError, sqlite3.Error) as exc:
        raise ValueError(f"Cannot load {path} as table {name!r}: {exc}") from exc


@click.command(
    "sql",
    short_help="Join Results and CSVs, group answers, or score responses with SQLite.",
)
@click.argument("file_path", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--as",
    "primary_name",
    default="self",
    show_default=True,
    help="Use this SQL table name for the primary Results file.",
)
@click.option(
    "--table",
    "tables",
    type=(str, click.Path(exists=True, path_type=Path)),
    multiple=True,
    metavar="NAME FILE",
    help="Add a saved Results or UTF-8 CSV as a named table. Repeat to join more inputs.",
)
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
    "--limit",
    type=click.IntRange(min=1),
    help="Maximum preview rows (default 20). For a CSV subset use LIMIT in the query.",
)
def results_sql(
    file_path, primary_name, tables, query, query_file, column, output_path, limit
):
    """Query one row per Results record using SQLite, without running inference.

    The primary Results table is self by default. Use --as spring to run an
    existing query that calls it spring. For another wave or recruitment roster,
    use --table followup after.ep --table roster roster.csv and JOIN by ID.
    Results keep native types. CSV cells are text, including leading zeros and
    empty strings. Cast numeric measures in your query when needed.

    Use brackets around qualified input columns such as [answer.rating].
    To see available fields, use ep results columns --file RESULTS.ep.
    Use AS to name calculated columns in the exported report. List answers are
    JSON arrays. For individual choices join json_each([answer.choices]); its
    key is the zero-based position and its value is the choice.
    """
    if (query is None) == (query_file is None):
        error(
            "USAGE_ERROR",
            "Supply exactly one of --query or --query-file.",
            exit_code=EXIT_USAGE,
        )
    if output_path and limit is not None:
        error(
            "USAGE_ERROR",
            "Use LIMIT inside the SQL to restrict a CSV export.",
            exit_code=EXIT_USAGE,
        )
    names = set()
    for name in [primary_name, *(alias for alias, _ in tables)]:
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
        sources = [file_path.resolve(), *(path.resolve() for _, path in tables)]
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
    try:
        statement = query_file.read_text(encoding="utf-8-sig") if query_file else query
        with closing(sqlite3.connect(":memory:")) as database:
            _add_results_table(database, primary_name, file_path, column)
            for name, path in tables:
                if path.suffix.lower() == ".csv":
                    _add_csv_table(database, name, path)
                else:
                    _add_results_table(database, name, path)
            database.set_authorizer(_read_only)
            cursor = database.execute(statement)
            if cursor.description is None:
                raise ValueError("The query must return a table.")
            names = [item[0] for item in cursor.description]
            if len(set(names)) != len(names):
                raise ValueError("Use unique AS aliases for duplicate output columns.")
            if output_path:
                with private_output(output_path) as temporary, temporary.open(
                    "w", encoding="utf-8", newline=""
                ) as stream:
                    writer = csv.writer(stream)
                    writer.writerow(names)
                    count = 0
                    for row in cursor:
                        writer.writerow(row)
                        count += 1
                data = {"columns": names, "row_count": count, "path": str(output_path)}
            else:
                limit = limit or 20
                rows = cursor.fetchmany(limit + 1)
                data = {
                    "columns": names,
                    "rows": [dict(zip(names, row)) for row in rows[:limit]],
                    "truncated": len(rows) > limit,
                }
        output(data)
    except sqlite3.Error as exc:
        suggestion = "Use one read-only query on the primary Results table and any named --table inputs. Check the available fields with ep results columns --file."
        if "ORDER BY term does not match any column in the result set" in str(exc):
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
            suggestion="Use one read-only query on the primary Results table and any named --table inputs. Check qualified Results column names with ep results columns --file.",
            exit_code=EXIT_VALIDATION,
        )
