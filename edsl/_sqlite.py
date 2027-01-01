"""Shared read-only query execution for Results and the CLI."""

import re
import sqlite3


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
                return (
                    strict_identifier(match)
                    if match.start() == occurrence.start()
                    or token.startswith(("--", "/*"))
                    else token
                )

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


def execute_read_only(database, statement):
    """Run a single SELECT on a dedicated connection after loading its tables."""
    # SQLite connects JSON virtual tables lazily and reads their schema.
    # Initialize the available modules before making the connection read-only.
    for (module,) in database.execute(
        "SELECT name FROM pragma_module_list WHERE name IN ('json_each','json_tree')"
    ):
        database.execute(f"SELECT * FROM {module}('[]') LIMIT 0")
    database.set_authorizer(_read_only)
    try:
        _check_quoted_columns(database, statement)
        cursor = database.execute(statement)
    except sqlite3.Warning as exc:
        # Python 3.10 raises Warning for multiple statements. Match 3.11+.
        raise sqlite3.ProgrammingError(str(exc)) from exc
    if cursor.description is None:
        raise ValueError("The query must return a table.")
    names = [item[0] for item in cursor.description]
    if len(set(names)) != len(names):
        raise ValueError("Use unique AS aliases for duplicate output columns.")
    return cursor
