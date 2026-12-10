"""Declare a read-only table inside an ordinary portable Machine.view."""

from .dsl import Expr, record
from .exceptions import SharedStateAuthoringError


def dashboard_table(title, *, columns, rows, metrics=None, choice_matrix=None):
    """Project a sequence of records with ordered columns and optional scalar metrics.

    Keys in columns select row fields and values are display labels. Metrics map
    labels to expressions. Dashboard expressions have no respondent context.
    For a color-coded comparison, choice_matrix names the positive, tentative
    and negative choices and provides a best_label heading. The first column
    labels the rows. Subsequent columns each contain one choice per row.
    The result is a regular portable record, also available on machine reads.
    """
    if not isinstance(title, str) or not title.strip():
        raise SharedStateAuthoringError("A dashboard table requires a title.")
    if (
        not isinstance(columns, dict)
        or not columns
        or not all(
            isinstance(item, str) and item.strip()
            for pair in columns.items()
            for item in pair
        )
    ):
        raise SharedStateAuthoringError(
            "Dashboard columns require field names and labels."
        )
    if metrics is None:
        metrics = {}
    if not isinstance(metrics, dict) or not all(
        isinstance(k, str) and k.strip() for k in metrics
    ):
        raise SharedStateAuthoringError("Dashboard metrics require labels.")
    # A choice matrix uses its first column for the respondent and ranks the
    # remaining columns by fewest negative, then most positive responses.
    presentation = {}
    if choice_matrix is not None:
        keys = {"positive", "tentative", "negative", "best_label"}
        if (
            len(columns) < 2
            or not isinstance(choice_matrix, dict)
            or set(choice_matrix) != keys
            or not all(isinstance(v, str) and v.strip() for v in choice_matrix.values())
            or len({choice_matrix[k] for k in ("positive", "tentative", "negative")})
            != 3
        ):
            raise SharedStateAuthoringError(
                "A choice matrix needs a row label, at least one choice column, "
                "distinct positive, tentative and negative values, and a best_label."
            )
        presentation["choice_matrix"] = choice_matrix
    pending = [rows, metrics]
    while pending:
        item = pending.pop()
        if isinstance(item, Expr):
            if item.op == "ref" and item.kwargs.get("namespace") in {
                "current",
                "input",
            }:
                raise SharedStateAuthoringError(
                    "Dashboard tables cannot depend on a respondent or command input."
                )
            pending.extend((item.args, item.kwargs))
        elif isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, (tuple, list)):
            pending.extend(item)
    return record(
        format="edsl.dashboard.table.v1",
        title=title,
        columns=[{"key": key, "label": label} for key, label in columns.items()],
        rows=rows,
        metrics=metrics,
        **presentation,
    )
