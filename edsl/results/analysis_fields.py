"""Field access and scalar identity for offline Results analysis."""

import math

from edsl._persona_aliases import stored_column_name
from .completion_summary import _answer_present


def fields(results, columns):
    """Read aligned qualified columns, preserving absent cells and stored names."""
    columns = list(columns)
    available = set(results.columns)
    if results.survey is not None:
        available.update(f"answer.{name}" for name in results.survey.question_names)
    paths = []
    for column in columns:
        if not isinstance(column, str) or stored_column_name(column) not in available:
            raise ValueError(
                f"Unknown Results column {column!r}. Use qualified column names."
            )
        paths.append(stored_column_name(column).split(".", 1))
    for row in results:
        data = row.sub_dicts
        yield tuple(data.get(group, {}).get(name) for group, name in paths)


def scalar_key(value):
    """Keep booleans distinct from numbers, and lexical IDs distinct from both."""
    if (
        not _answer_present(value)
        or not isinstance(value, (str, int, float))
        or (isinstance(value, float) and not math.isfinite(value))
    ):
        raise ValueError("Expected a nonblank string, boolean or finite number.")
    return (isinstance(value, bool), value)


def key_columns(columns):
    if isinstance(columns, str):
        columns = [columns]
    columns = tuple(columns)
    if (
        not columns
        or not all(isinstance(c, str) and c for c in columns)
        or len(set(map(stored_column_name, columns))) != len(columns)
    ):
        raise ValueError("Supply one or more distinct matching columns.")
    return columns
