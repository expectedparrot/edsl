"""Sample complete interviews or preview selected columns from a saved Results object."""

import json
import random
from pathlib import Path

import click
from edsl._persona_aliases import stored_column_name

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_USAGE,
    error,
    load_results_object,
    output,
    save_edsl_object,
)
from .results import _category_key, _results_input


def _draw(source, eligible, fields, rows, seed):
    rng = random.Random(seed)
    count = max(0, rows)  # Historically a negative row count returned an empty sample.
    if not fields:
        return rng.sample(range(len(eligible)), min(count, len(eligible))), {}

    for field in fields:
        if stored_column_name(field) not in source.columns:
            error(
                "USAGE_ERROR",
                f"Unknown grouping column: {field}.",
                "Use a fully qualified field from ep results columns.",
                exit_code=EXIT_USAGE,
            )

    qualified = [stored_column_name(field).split(".", 1) for field in fields]

    def group_keys(results):
        for record in results:
            values = record.sub_dicts
            yield tuple(_category_key(values[kind].get(name)) for kind, name in qualified)

    # Include counters with no eligible interviews when a filter excludes a whole group.
    groups = {key: [] for key in group_keys(source)} if eligible is not source else {}
    for index, key in enumerate(group_keys(eligible)):
        groups.setdefault(key, []).append(index)

    indices = []
    summary = []
    for key, members in groups.items():
        selected = rng.sample(members, min(count, len(members)))
        indices.extend(selected)
        summary.append(
            {
                "group": {field: json.loads(value) for field, value in zip(fields, key)},
                "eligible_count": len(members),
                "sample_count": len(selected),
            }
        )
    return indices, {"group_by": list(fields), "groups": summary}


@click.command(
    "sample", short_help="Draw seeded interviews, optionally per group, and save a Results packet."
)
@_results_input()
@click.option(
    "--column",
    multiple=True,
    help="Column to include in the inline preview. Repeat for multiple columns.",
)
@click.option("--filter", "-f", "filter_expr", help="Filter eligible interviews before drawing.")
@click.option(
    "--rows",
    "--limit",
    default=5,
    type=int,
    show_default=True,
    help="Maximum interviews to draw, per group when --group-by is supplied.",
)
@click.option("--seed", default=42, type=int, show_default=True, help="Random seed.")
@click.option(
    "--group-by",
    "fields",
    multiple=True,
    help="Fully qualified field. Repeat to draw within combinations.",
)
@click.option(
    "--output",
    "-o",
    "destination",
    type=click.Path(path_type=Path),
    help="Save complete interviews and the survey in a Results .ep package.",
)
def sample(file_path, column, filter_expr, rows, seed, fields, destination):
    """Draw without replacement from eligible Results rows.

    With the same source order, filter, group fields and seed, the draw repeats.
    Groups smaller than the requested draw contribute all their eligible rows.

    \b
    Examples:
      ep results sample results.ep --rows 20 --seed 123
      ep results sample results.ep --column answer.q0 --column agent.age
      ep results sample visits.ep --filter "answer.followup == 'Yes'" --group-by scenario.counter --rows 3 --seed 41 -o lead.ep
    """
    if destination is not None:
        if column:
            error(
                "USAGE_ERROR",
                "--column selects preview fields; a saved Results packet contains complete rows.",
                "Omit --column to save the packet, or omit --output for a column preview.",
                exit_code=EXIT_USAGE,
            )
        if destination.suffix != ".ep" or destination.resolve().is_relative_to(
            Path(file_path).resolve()
        ):
            error(
                "USAGE_ERROR",
                "Choose a separate .ep destination outside the input Results.",
                exit_code=EXIT_USAGE,
            )
    try:
        source = load_results_object(file_path, sync_coop=False)
        eligible = source.filter(filter_expr) if filter_expr else source
        indices, breakdown = _draw(source, eligible, fields, rows, seed)
        report = {
            "seed": seed,
            "row_count": len(eligible),
            "sample_count": len(indices),
            **breakdown,
        }
        if destination is None:
            # Resolve preview columns on all eligible rows, even when the draw omits a field.
            dataset = (eligible or source).select(*column)
            columns = {}
            for entry in dataset:
                columns.update(entry)
            report["data"] = [
                {field: values[i] for field, values in columns.items()} for i in indices
            ]
        else:
            from edsl import Results

            packet = Results(
                survey=source.survey,
                data=[eligible[i] for i in indices],
                created_columns=source.created_columns,
            )
            report["saved"] = save_edsl_object(packet, str(destination), sync_coop=False)
        output(report)
    except Exception as exc:
        error("RUN_ERROR", f"Sample failed: {exc}", exit_code=EXIT_ERROR)
