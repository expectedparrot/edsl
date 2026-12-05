"""Build a factorial design from local ScenarioLists."""

from functools import reduce
from math import prod
from operator import mul
from pathlib import Path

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


@click.command("cross")
@click.argument("inputs", nargs=-1, required=True, type=click.Path(exists=True))
@click.option(
    "--check-only", is_flag=True, help="Report the design size without building it."
)
@click.option(
    "--output",
    "-o",
    "destination",
    help="Write the combined ScenarioList to a separate file, or '-' for JSON.",
)
def cross_scenarios(inputs, check_only, destination):
    """Create every combination of rows from two or more scenario lists.

    The first input varies slowest. Repeated rows remain distinct design units.
    All inputs must use distinct field names.

    \b
    ep scenarios cross branches.ep wordings.ep windows.ep --check-only
    ep scenarios cross branches.ep wordings.ep windows.ep -o invitations.ep
    """
    from edsl import ScenarioList

    if len(inputs) < 2 or check_only == bool(destination):
        error(
            "USAGE_ERROR",
            "Supply at least two input lists and choose --check-only or --output.",
            exit_code=EXIT_USAGE,
        )
    if destination and destination != "-":
        dest = Path(destination)
        if any(
            dest.resolve().is_relative_to(Path(path).resolve())
            or (dest.exists() and dest.samefile(path))
            for path in inputs
        ):
            error(
                "USAGE_ERROR",
                "Choose an output separate from the input lists.",
                exit_code=EXIT_USAGE,
            )

    factors = []
    field_sources = {}
    codebook = {}
    try:
        for path in inputs:
            factor = load_any_object(path, preview=True)
            if not isinstance(factor, ScenarioList):
                error(
                    "UNSUPPORTED_OBJECT",
                    f"{path} must contain a ScenarioList.",
                    exit_code=EXIT_USAGE,
                )
            fields = factor.parameters
            overlap = fields & field_sources.keys()
            if overlap:
                field = min(overlap)
                error(
                    "VALIDATION_ERROR",
                    f"Field {field!r} occurs in both {field_sources[field]} and {path}.",
                    "Use ep scenarios transform --rename OLD=NEW on one list before crossing them.",
                    EXIT_VALIDATION,
                )
            field_sources.update(dict.fromkeys(fields, path))
            for field, definition in factor.codebook.items():
                if field in codebook and definition != codebook[field]:
                    error(
                        "VALIDATION_ERROR",
                        f"Conflicting codebook entries for {field!r} in {path}.",
                        exit_code=EXIT_VALIDATION,
                    )
                codebook[field] = definition
            factors.append(factor)

        count = prod(map(len, factors))
        receipt = {
            "inputs": [
                {"path": path, "rows": len(factor)}
                for path, factor in zip(inputs, factors)
            ],
            "scenario_count": count,
        }
        if check_only:
            output(receipt)
            return
        design = reduce(mul, factors) if count else ScenarioList([])
        design.codebook = codebook
        saved = save_edsl_object(design, destination, sync_coop=False)
        if not raw_output_written(saved):
            output({**receipt, "saved": saved})
    except Exception as exc:
        error("SCENARIOS_CROSS_ERROR", str(exc), exit_code=EXIT_ERROR)
