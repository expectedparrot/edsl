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


@click.command(
    "sql", short_help="Group, score or tabulate ranked answers with SQLite."
)
@click.argument("file_path", type=click.Path(exists=True, path_type=Path))
@click.option("--query", help="A SQLite SELECT or WITH query on the table self.")
@click.option(
    "--query-file",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Read the query from a UTF-8 SQL file.",
)
@click.option(
    "--column",
    multiple=True,
    help="Load only these Results columns. Repeat for additional columns.",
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
def results_sql(file_path, query, query_file, column, output_path, limit):
    """Query one row per Results record using SQLite, without running inference.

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
    if output_path:
        target = output_path.resolve()
        if (
            target.suffix.lower() != ".csv"
            or target in (file_path.resolve(), query_file and query_file.resolve())
            or file_path.resolve() in target.parents
        ):
            error(
                "USAGE_ERROR",
                "Choose a separate .csv output outside the input package.",
                exit_code=EXIT_USAGE,
            )
    try:
        statement = query_file.read_text(encoding="utf-8-sig") if query_file else query
        results = load_results_object(str(file_path))
        dataset = results.select(*column)
        with closing(dataset._db(remove_prefix=False)) as database:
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
        suggestion = "Use one read-only query on self. Check the available fields with ep results columns --file."
        if "ORDER BY term does not match any column in the result set" in str(exc):
            suggestion = (
                "After UNION, INTERSECT or EXCEPT, sort by a result column. "
                "For a custom sorting expression, wrap the combined query: "
                "SELECT * FROM ( ... ) AS report ORDER BY expression."
            )
        error("VALIDATION_ERROR", str(exc), suggestion=suggestion, exit_code=EXIT_VALIDATION)
    except OSError as exc:
        error("IO_ERROR", str(exc), exit_code=EXIT_ERROR)
    except Exception as exc:
        error(
            "VALIDATION_ERROR",
            str(exc),
            suggestion="Use one read-only query on self. Check qualified Results column names with ep results columns --file.",
            exit_code=EXIT_VALIDATION,
        )
