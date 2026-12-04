"""Construct a matched comparison table for a local Results query."""

from edsl.cli_shared import EXIT_USAGE, EXIT_VALIDATION, error


def add_pairs(database, source, columns, axis, levels, answer, keys):
    if not keys or len(set(keys)) != len(keys):
        error(
            "USAGE_ERROR",
            "Supply distinct matching fields with --on.",
            details={"available": columns},
            suggestion="Repeat --on for the participant, scenario and simulation attempt that identify one observation from each side.",
            exit_code=EXIT_USAGE,
        )
    unknown = [field for field in (*keys, axis, answer) if field not in columns]
    if unknown:
        error(
            "USAGE_ERROR",
            f"Pairing field not loaded: {unknown[0]}.",
            suggestion="Use ep results columns --file to find the full field names. Include the fields when using --column.",
            exit_code=EXIT_USAGE,
        )
    if axis in keys or answer in keys or answer == axis:
        error(
            "USAGE_ERROR",
            "The grouping keys, comparison axis and answer must be separate fields.",
            exit_code=EXIT_USAGE,
        )

    def quoted(identifier):
        return '"' + identifier.replace('"', '""') + '"'

    axis, answer, table = map(quoted, (axis, answer, source))
    key_fields = ", ".join(map(quoted, keys))
    choices = [
        row[0]
        for row in database.execute(
            f"SELECT DISTINCT {axis} FROM {table} WHERE {axis} IS NOT NULL ORDER BY 1"
        )
    ]
    if not levels:
        levels = choices
    if (
        len(levels) != 2
        or levels[0] == levels[1]
        or not all(isinstance(v, str) and v in choices for v in levels)
    ):
        error(
            "VALIDATION_ERROR",
            "Pairing requires two distinct stored text levels.",
            details={"available_levels": choices[:25], "level_count": len(choices)},
            suggestion="Select two stored labels using --levels LEFT RIGHT. Use --across to choose another comparison field.",
            exit_code=EXIT_VALIDATION,
        )
    left, right = levels
    has_null_key = " OR ".join(f"{quoted(k)} IS NULL" for k in keys)
    if database.execute(
        f"SELECT 1 FROM {table} WHERE {axis} IN (?,?) AND ({has_null_key}) LIMIT 1",
        (left, right),
    ).fetchone():
        error(
            "VALIDATION_ERROR",
            "A comparison record is missing a pairing key.",
            suggestion="Choose complete identifiers before matching records.",
            exit_code=EXIT_VALIDATION,
        )
    database.execute(
        f"""
        CREATE TEMP TABLE pairs AS SELECT {key_fields},
            COUNT(CASE WHEN {axis}=? THEN 1 END) AS left_rows,
            COUNT(CASE WHEN {axis}=? THEN 1 END) AS right_rows,
            MAX(CASE WHEN {axis}=? THEN {answer} END) AS left_value,
            MAX(CASE WHEN {axis}=? THEN {answer} END) AS right_value
        FROM {table} WHERE {axis} IN (?,?) GROUP BY {key_fields}
    """,
        (left, right, left, right, left, right),
    )
    duplicate = database.execute(
        f"SELECT {key_fields}, left_rows, right_rows FROM pairs WHERE left_rows>1 OR right_rows>1 LIMIT 1"
    ).fetchone()
    fields = [*keys, "left_rows", "right_rows", "left_value", "right_value"]
    if duplicate:
        error(
            "VALIDATION_ERROR",
            "More than one source row for the same side and pairing key.",
            details=dict(zip([*keys, "left_rows", "right_rows"], duplicate)),
            suggestion="Add a missing identifier such as iteration.iteration or scenario ID with --on. Decide explicitly how to handle genuine repeats.",
            exit_code=EXIT_VALIDATION,
        )
    total, complete, absent, no_answer = database.execute(
        """
        SELECT COUNT(*),
               COUNT(CASE WHEN left_value IS NOT NULL AND right_value IS NOT NULL THEN 1 END),
               COUNT(CASE WHEN left_rows=0 OR right_rows=0 THEN 1 END),
               COUNT(CASE WHEN left_rows=1 AND right_rows=1 AND (left_value IS NULL OR right_value IS NULL) THEN 1 END)
        FROM pairs
    """
    ).fetchone()
    return fields, {
        "left": left,
        "right": right,
        "total_pairs": total,
        "complete_pairs": complete,
        "pairs_with_absent_row": absent,
        "pairs_with_both_rows_but_missing_answer": no_answer,
    }
