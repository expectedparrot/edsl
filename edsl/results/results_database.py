"""Reusable in-memory snapshots of one or more Results objects."""

from __future__ import annotations

import sqlite3

from edsl._sqlite import execute_read_only
from .relational import describe_database, export_database, populate_database


class ResultsDatabase:
    """Query one Results object or a mapping of result-set names to Results.

    Entering the context takes a snapshot. Each query uses that same snapshot
    until the context closes. Re-enter to rebuild from the source Results.
    """

    def __init__(self, results, *, engine="sqlite", columns=()):
        if engine not in ("sqlite", "duckdb"):
            raise ValueError("Choose sqlite or duckdb.")
        self._results = results
        self._columns = columns
        self.engine = engine
        self._db = None

    def __enter__(self):
        if self._db is not None:
            raise RuntimeError("This database session is already open.")
        if self.engine == "duckdb":
            import duckdb

            db = duckdb.connect(":memory:", config={"enable_external_access": False})
        else:
            db = sqlite3.connect(":memory:")
        try:
            populate_database(db, self._results, columns=self._columns)
        except BaseException:
            db.close()
            raise
        self._db = db
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        """Release the snapshot and its database connection."""
        if self._db is not None:
            self._db.close()
            self._db = None

    def _connection(self):
        if self._db is None:
            raise RuntimeError("Open a database session with a 'with' block first.")
        return self._db

    def schema(self):
        """Describe tables, views, row counts, keys and runnable query examples."""
        return describe_database(self._connection())

    def sql(self, query, *, transpose=False, transpose_by=None):
        """Return a Dataset for one read-only SQL query."""
        from .results import Results

        db = self._connection()
        if self.engine == "duckdb":
            import duckdb

            statements = db.extract_statements(query)
            if (
                len(statements) != 1
                or statements[0].type != duckdb.StatementType.SELECT
            ):
                raise ValueError("Supply a single SELECT or WITH query.")
            cursor = db.execute(statements[0])
            names = [field[0] for field in cursor.description]
            if len(set(names)) != len(names):
                raise ValueError("Use unique AS aliases for duplicate output columns.")
            rows = cursor.fetchall()
        else:
            try:
                cursor = execute_read_only(db, query)
                names = [field[0] for field in cursor.description]
                rows = cursor.fetchall()
            finally:
                # Python 3.10 treats None as a callback that denies the next
                # statement. Restore access for schema inspection between queries.
                db.set_authorizer(lambda *_: sqlite3.SQLITE_OK)
        return Results._sql_dataset(names, rows, transpose, transpose_by)

    def to_explorer(self, filename, *, title=None):
        """Write an offline HTML explorer with all selected data, including sensitive fields.

        An open SQLite session exports its snapshot. Outside a session this
        builds a fresh SQLite snapshot, regardless of the session engine.
        """
        from .explorer import export_explorer

        if self._db is not None and self.engine != "sqlite":
            raise RuntimeError(
                "Export outside the DuckDB session to build a SQLite explorer."
            )
        return export_explorer(
            self._results,
            filename,
            columns=self._columns,
            title=title,
            snapshot=self._db,
        )

    def to_database(self, filename, *, format=None):
        """Build a new file from the sources outside an active session."""
        if self._db is not None:
            raise RuntimeError(
                "Export the sources outside the session to build a new database."
            )
        return export_database(
            self._results, filename, columns=self._columns, format=format
        )
