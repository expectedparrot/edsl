"""Local many-to-one ScenarioList joins and coverage diagnostics."""

import click

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    load_any_object,
    output,
    raw_output_written,
    save_edsl_object,
)


def _key(row, fields, side, index):
    missing = [name for name in fields if name not in row]
    if missing:
        error(
            "VALIDATION_ERROR",
            f"{side} row {index} is missing join fields {missing}.",
            "Check the field names and supply a key on each row.",
            EXIT_VALIDATION,
        )
    values = tuple(row[field] for field in fields)
    try:
        hash(values)
    except TypeError:
        error(
            "VALIDATION_ERROR",
            f"{side} row {index} has a non-scalar join key.",
            "Use scalar fields such as codes, names, or numbers.",
            EXIT_VALIDATION,
        )
    return values


def _input_example(index, row, id_field):
    example = {"input_row": index}
    if id_field:
        if id_field not in row:
            error(
                "VALIDATION_ERROR",
                f"Input row {index} has no ID field {id_field!r}.",
                "Choose an existing --id-field or omit it.",
                EXIT_VALIDATION,
            )
        example["id"] = row[id_field]
    return example


def _duplicate_details(
    left, lookup, fields, key, first, second, id_field, max_examples
):
    # Only read the input again on a duplicate, to identify the records affected.
    count = 0
    examples = []
    for index, row in enumerate(left, 1):
        if _key(row, fields, "Input", index) == key:
            count += 1
            if len(examples) < max_examples:
                examples.append(_input_example(index, row, id_field))
    a, b = lookup[first - 1], lookup[second - 1]
    differences = {}
    for name in sorted((set(a) & set(b)) - set(fields)):
        values = [a[name], b[name]]
        if values[0] != values[1] and all(
            isinstance(v, (str, int, float, bool, type(None))) for v in values
        ):
            differences[name] = [
                v[:120] + "…" if isinstance(v, str) and len(v) > 120 else v
                for v in values
            ]
            if len(differences) == 10:
                break
    return {
        "key": dict(zip(fields, key)),
        "lookup_rows": [first, second],
        "sample_value_differences": differences,
        "affected_input_rows": count,
        "affected_examples": examples,
        "examples_truncated": count > len(examples),
    }


def _coverage(left, lookup, fields, id_field, max_examples, require_match):
    shared = (left.parameters & lookup.parameters) - set(fields)
    if shared:
        error(
            "VALIDATION_ERROR",
            f"Overlapping non-key fields: {sorted(shared)}.",
            "Select or rename the overlapping fields with ep scenarios transform before joining.",
            EXIT_VALIDATION,
        )

    lookup_rows = {}
    for index, row in enumerate(lookup, 1):
        key = _key(row, fields, "Lookup", index)
        if None in key:
            error(
                "VALIDATION_ERROR",
                f"Lookup row {index} has a null join key.",
                "Fill or remove incomplete lookup keys.",
                EXIT_VALIDATION,
            )
        if key in lookup_rows:
            error(
                "VALIDATION_ERROR",
                "Multiple lookup rows have the same join key.",
                "Correct the lookup table or add another --on field to distinguish the rows.",
                EXIT_VALIDATION,
                details=[
                    _duplicate_details(
                        left,
                        lookup,
                        fields,
                        key,
                        lookup_rows[key],
                        index,
                        id_field,
                        max_examples,
                    )
                ],
            )
        lookup_rows[key] = index

    missing_count = 0
    examples = []
    for index, row in enumerate(left, 1):
        key = _key(row, fields, "Input", index)
        example = _input_example(index, row, id_field)
        if key not in lookup_rows:
            missing_count += 1
            if len(examples) < max_examples:
                examples.append({**example, "key": dict(zip(fields, key))})

    coverage = {
        "on": list(fields),
        "input_rows": len(left),
        "lookup_rows": len(lookup),
        "matched_rows": len(left) - missing_count,
        "unmatched_rows": missing_count,
        "unmatched_examples": examples,
        "examples_truncated": missing_count > len(examples),
    }
    if id_field:
        coverage["id_field"] = id_field
    if require_match and missing_count:
        error(
            "VALIDATION_ERROR",
            f"{missing_count} input rows have no lookup match.",
            "Correct the lookup keys or omit --require-match to keep unmatched rows.",
            EXIT_VALIDATION,
            details=[coverage],
        )
    return coverage


@click.command("join")
@click.argument("input_path", type=click.Path(exists=True))
@click.argument("lookup_path", type=click.Path(exists=True))
@click.option(
    "--on",
    "fields",
    required=True,
    multiple=True,
    metavar="FIELD",
    help="Shared key field. Repeat for a composite key. Lookup keys must be unique.",
)
@click.option(
    "--id-field",
    help="Include this input identifier in the unmatched row examples.",
)
@click.option(
    "--max-examples",
    type=click.IntRange(min=0),
    default=10,
    show_default=True,
    help="Maximum unmatched rows to include in the receipt. Counts always cover all rows.",
)
@click.option(
    "--require-match",
    is_flag=True,
    help="Fail before saving if any input row has no match.",
)
@click.option(
    "--output",
    "-o",
    "output_path",
    help="Destination ScenarioList .ep or JSON file.",
)
@click.option(
    "--check-only",
    is_flag=True,
    help="Check lookup uniqueness and coverage without creating an output.",
)
def join_scenarios(
    input_path,
    lookup_path,
    fields,
    id_field,
    max_examples,
    require_match,
    output_path,
    check_only,
):
    """Check a lookup or left-join it to scenarios in input order.

    Every input row is retained, including repeated keys. Unmatched rows get
    nulls for fields supplied by the lookup table.

    \b
    ep scenarios join visits.ep rates.ep --on site --on period --id-field visit_id -o priced.ep
    """
    from edsl import ScenarioList

    if check_only == bool(output_path):
        error(
            "USAGE_ERROR",
            "Choose --check-only or --output PATH.",
            "Use --check-only to audit the inputs, or --output to save the joined scenarios.",
            EXIT_USAGE,
        )
    try:
        left = load_any_object(input_path, preview=True)
        lookup = load_any_object(lookup_path, preview=True)
        if not isinstance(left, ScenarioList) or not isinstance(lookup, ScenarioList):
            error(
                "UNSUPPORTED_OBJECT",
                "Both inputs must be local ScenarioList objects.",
                "For a CSV lookup, first use ep scenarios create --from-csv.",
                EXIT_USAGE,
            )
        coverage = _coverage(
            left, lookup, fields, id_field, max_examples, require_match
        )
        if check_only:
            output(coverage)
            return
        joined = (
            left.left_join(lookup, by=list(fields))
            if left and lookup
            else ScenarioList(list(left))
        )
        joined.codebook = {**(lookup.codebook or {}), **(left.codebook or {})}
        saved = save_edsl_object(joined, output_path)
        if not raw_output_written(saved):
            output({"saved": saved, **coverage})
    except Exception as exc:
        error("SCENARIOS_JOIN_ERROR", str(exc), exit_code=EXIT_ERROR)
