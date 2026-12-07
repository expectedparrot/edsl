"""Read tabular records from a saved ScenarioList."""

import json
import shlex
from pathlib import Path

import click

from edsl.cli_shared import (
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    load_any_object,
    output,
    private_output,
    write_json_rows,
)


def scenario_export_commands(source):
    """Suggest complete data exports alongside a local package preview."""
    path = Path(source)
    return {
        f"export_{suffix}": shlex.join(
            [
                "ep",
                "scenarios",
                "export",
                "-o",
                str(path.with_suffix(f".rows.{suffix}")),
                "--",
                str(path),
            ]
        )
        for suffix in ("json", "ndjson")
    }


@click.command("show")
@click.argument("scenarios_path", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--offset",
    type=click.IntRange(min=0),
    default=0,
    show_default=True,
    help="Skip this many rows.",
)
@click.option(
    "--limit",
    type=click.IntRange(min=0),
    default=10,
    show_default=True,
    help="Maximum rows. Use 0 for all remaining rows.",
)
@click.option(
    "--output",
    "-o",
    "output_path",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write the selected rows as a JSON array instead of including them in stdout.",
)
def show(scenarios_path, offset, limit, output_path):
    """Preview scenario rows in saved order. Use ep scenarios export to write every row."""
    obj = _load_scenarios(scenarios_path)
    try:
        end = min(offset + limit, len(obj)) if limit else len(obj)
        rows = [obj[i].to_dict(add_edsl_version=False) for i in range(offset, end)]
        data = {
            "object_type": "ScenarioList",
            "total_rows": len(obj),
            "offset": offset,
            "returned_rows": len(rows),
            "has_more": end < len(obj),
        }
        warnings = []
        if len(rows) < len(obj):
            warnings.append(
                {
                    "code": "PARTIAL_SCENARIO_ROWS",
                    "message": f"This selection contains {len(rows)} of {len(obj)} rows.",
                    "suggestion": "Use ep scenarios export for a complete file, or show --limit 0 from offset 0 for every row.",
                }
            )
        if output_path is None:
            output({**data, "rows": rows}, warnings=warnings)
            return
        _check_destination(scenarios_path, output_path, {".json"})
        with private_output(output_path) as temp:
            temp.write_text(
                json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        output(
            {**data, "saved": {"path": str(output_path), "format": "json"}},
            warnings=warnings,
        )
    except Exception as exc:
        error(
            "VALIDATION_ERROR",
            str(exc),
            suggestion="Pass a saved ScenarioList and a separate JSON output path.",
            exit_code=EXIT_VALIDATION,
        )


def _load_scenarios(scenarios_path):
    from edsl import ScenarioList

    try:
        obj = load_any_object(str(scenarios_path), preview=True)
    except Exception as exc:
        suggestion = "Pass a saved ScenarioList."
        if scenarios_path.suffix == ".ep":
            suggestion = (
                "If you have the source CSV, rebuild into a new file, for example "
                "'ep scenarios create --from-csv SOURCE.csv --output rebuilt.ep'. "
                "Run 'ep scenarios show rebuilt.ep --limit 1' and check total_rows."
            )
        error(
            "VALIDATION_ERROR",
            str(exc),
            suggestion=suggestion,
            exit_code=EXIT_VALIDATION,
        )

    if not isinstance(obj, ScenarioList):
        error(
            "VALIDATION_ERROR",
            f"Expected ScenarioList, found {type(obj).__name__}.",
            suggestion="Pass a saved ScenarioList.",
            exit_code=EXIT_VALIDATION,
        )
    return obj


def _check_destination(source, destination, suffixes):
    same = destination.exists() and destination.samefile(source)
    inside = source.is_dir() and source.resolve() in destination.resolve().parents
    if same or inside or destination.suffix.lower() not in suffixes:
        error(
            "USAGE_ERROR",
            f"Choose a separate output file ending in {' or '.join(sorted(suffixes))}.",
            exit_code=EXIT_USAGE,
        )


@click.command("export")
@click.argument("scenarios_path", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--output",
    "-o",
    "output_path",
    required=True,
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write all rows as a JSON array (.json) or one object per line (.jsonl, .ndjson).",
)
def export_scenarios(scenarios_path, output_path):
    """Export every scenario row in saved order for another application.

    \b
    ep scenarios export listings.ep -o listings.json
    ep scenarios export listings.ep -o listings.ndjson
    """
    _check_destination(scenarios_path, output_path, {".json", ".jsonl", ".ndjson"})
    obj = _load_scenarios(scenarios_path)
    lines = output_path.suffix.lower() != ".json"
    try:
        with private_output(output_path) as temp:
            rows = (row.to_dict(add_edsl_version=False) for row in obj)
            write_json_rows(temp, rows, lines=lines)
    except (OSError, ValueError, TypeError) as exc:
        error(
            "EXPORT_ERROR",
            f"Could not export scenarios: {exc}",
            exit_code=EXIT_VALIDATION,
        )
    output(
        {
            "exported_rows": len(obj),
            "saved": {"path": str(output_path), "format": "jsonl" if lines else "json"},
        }
    )
