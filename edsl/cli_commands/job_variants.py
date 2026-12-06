"""Summarize the assignment schedule of a saved job before fieldwork."""

from collections import Counter
from collections.abc import Mapping
from contextlib import ExitStack
import csv
import json
from pathlib import Path
from types import SimpleNamespace

import click

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    output,
    private_output,
)
from .job_prompt_preview import load_assignment_schedule


def _normalize_numbers(value):
    # JSON numbers have the same value in forms such as 1 and 1.0. Keep IDs
    # supplied as strings and booleans distinct, including inside a group label.
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {name: _normalize_numbers(item) for name, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalize_numbers(item) for item in value]
    return value


def assignment_group_key(values):
    return json.dumps(_normalize_numbers(values), sort_keys=True, allow_nan=False)


def field_value(interview, field):
    source, _, name = field.partition(".")
    if field == "iteration":
        value = interview.iteration
    elif field == "treatment.condition":
        if isinstance(interview, Mapping):
            assignment = interview.get("randomization", {}).get("treatment_assignment")
        else:
            assignment = getattr(interview, "treatment_assignment", None)
        if not assignment or assignment.get("condition") is None:
            raise ValueError(
                "This interview has no assigned treatment condition. For an arm "
                "stored in a scenario, use its scenario.FIELD instead."
            )
        value = assignment["condition"]
    elif source == "scenario" and name in interview.scenario:
        value = interview.scenario[name]
    elif source in ("agent", "persona") and name == "name":
        value = interview.agent.name
    elif source in ("agent", "persona") and name in interview.agent.traits:
        value = interview.agent.traits[name]
    elif field in ("agent.agent_name", "persona.agent_name"):
        value = interview.agent.name
    elif field == "model.model":
        value = interview.model.model
    elif field == "model.inference_service":
        value = interview.model._inference_service_
    elif source == "model" and name in interview.model.parameters:
        value = interview.model.parameters[name]
    else:
        raise ValueError(
            f"Missing assignment field {field!r}. Run ep jobs variants JOBS_FILE without options to list the available fields."
        )
    if value is None:
        raise ValueError(f"Assignment field {field!r} is null.")
    return value


def _unassigned_rows(job, fields):
    remaining = {}
    by_axis = {}
    for field in fields:
        axis, sep, name = field.partition(".")
        if axis == "persona":
            axis = "agent"
        if axis not in ("agent", "scenario", "model") or (sep and not name):
            raise ValueError(f"Expected agent, scenario or model, optionally followed by a field, got {field!r}.")
        labels = by_axis.setdefault(axis, [])
        if sep and field not in labels:
            labels.append(field)
    for axis, labels in by_axis.items():
        rows = remaining[axis] = {}
        for index, item in enumerate(getattr(job, axis + "s")):
            source = SimpleNamespace(**{axis: item})
            rows[index] = {"index": index, **{field: field_value(source, field) for field in labels}}
    return remaining


def _summarize(interviews, group_by, unique_by, expect_interviews, columns, writer, remaining):
    groups = {}
    seen = Counter()
    count = 0
    available_fields = None
    selected = tuple(dict.fromkeys((*group_by, *unique_by, *columns)))
    for index, interview in enumerate(interviews):
        count += 1
        for axis, candidates in remaining.items():
            if axis not in (interview.indices or {}):
                raise ValueError(f"The saved interview has no source {axis} index to check coverage.")
            candidates.pop(interview.indices[axis], None)
        if not group_by:
            names = {
                f"scenario.{k}" for k, v in interview.scenario.items() if v is not None
            }
            names.update(
                f"agent.{k}"
                for k, v in interview.agent.traits.items()
                if v is not None and k != "name"
            )
            names.update(("model.model", "model.inference_service", "iteration"))
            if (getattr(interview, "treatment_assignment", None) or {}).get("condition") is not None:
                names.add("treatment.condition")
            names.update(f"model.{k}" for k, v in interview.model.parameters.items() if v is not None)
            if interview.agent.name is not None:
                names.update(("agent.name", "agent.agent_name"))
            available_fields = (
                names if available_fields is None else available_fields & names
            )
        fields = {key: field_value(interview, key) for key in selected}
        if writer is not None:
            writer.writerow(
                (
                    json.dumps(fields[key], ensure_ascii=False)
                    if isinstance(fields[key], (list, dict))
                    else fields[key]
                )
                for key in columns
            )
        labels = {key: fields[key] for key in group_by}
        group_key = assignment_group_key(labels)
        group = groups.setdefault(
            group_key, {"values": labels, "interviews": 0, "interview_index": index}
        )
        group["interviews"] += 1
        if unique_by:
            key = assignment_group_key({name: fields[name] for name in unique_by})
            seen[key] += 1
    data = {"planned_interviews": count, "groups": list(groups.values())}
    if remaining:
        data["unassigned"] = {axis: list(rows.values()) for axis, rows in remaining.items()}
    if not group_by:
        data["available_fields"] = sorted(available_fields or ())
    if unique_by:
        duplicates = {key: n for key, n in seen.items() if n > 1}
        data.update(
            unique_keys=len(seen),
            duplicate_keys=len(duplicates),
            duplicate_examples=[
                {"values": json.loads(key), "interviews": duplicates[key]}
                for key in list(duplicates)[:5]
            ],
        )
    wrong_count = expect_interviews is not None and count != expect_interviews
    if wrong_count or data.get("duplicate_keys"):
        hint = (
            "Review the repeated keys in duplicate_examples and compare the saved "
            "rounds and conditions with the study protocol."
            if "treatment.condition" in unique_by and data.get("duplicate_keys")
            else "Check how agents and scenarios were combined. For aligned rows use ep jobs build --pair-agents-scenarios."
        )
        error(
            "ASSIGNMENT_MISMATCH",
            "The saved interview schedule failed the requested checks.",
            suggestion=hint,
            details=[{**data, "expected_interviews": expect_interviews}],
            exit_code=EXIT_VALIDATION,
        )
    return data


@click.command(
    "variants",
    short_help="Inspect assignments or export the planned interview schedule.",
)
@click.argument("jobs_path", type=click.Path(exists=True))
@click.option(
    "--group-by",
    multiple=True,
    metavar="FIELD",
    help="Group by a listed assignment field. Repeat for joint groups.",
)
@click.option(
    "--unique-by",
    multiple=True,
    metavar="FIELD",
    help="Require one interview per distinct key. Repeat for a composite key.",
)
@click.option(
    "--expect-interviews",
    type=click.IntRange(min=0),
    help="Require this total across the saved schedule.",
)
@click.option(
    "--csv",
    "--output",
    "csv_path",
    type=click.Path(path_type=Path, dir_okay=False),
    help="Write one CSV row per planned interview, including repeats, in schedule order.",
)
@click.option(
    "--column",
    "columns",
    multiple=True,
    metavar="FIELD",
    help="Select an assignment field for the CSV. Repeat in the desired column order.",
)
@click.option("--field", "named_fields", multiple=True, nargs=2, metavar="FIELD HEADING",
              help="Select and name a CSV column. Repeat in output order instead of --column.")
@click.option("--unassigned", multiple=True, metavar="AXIS[.FIELD]",
              help="List source rows with zero scheduled interviews. Repeat for agent, scenario or model, optionally naming a label field such as scenario.ticket_id.")
def variants(jobs_path, group_by, unique_by, expect_interviews, csv_path, columns, named_fields, unassigned):
    """Count assigned interviews and locate the first interview in each group.

    Use the returned interview indices with preview-prompt and test-case.
    Run without options to list available fields. To export a run sheet, use
    --csv schedule.csv --column agent.name --column model.model and add
    --column scenario.FIELD for the item ID in your job. For saved treatment
    schedules, iteration is the zero-based round and treatment.condition is the
    assigned condition name.
    """
    headings = columns
    if named_fields:
        if columns:
            error("USAGE_ERROR", "Use either --column or --field for the CSV.", exit_code=EXIT_USAGE)
        columns, headings = zip(*named_fields)
        if any(not h.strip() for h in headings) or len(set(headings)) != len(headings):
            error("USAGE_ERROR", "Use a distinct nonblank CSV heading for each field.", exit_code=EXIT_USAGE)
    if bool(csv_path) != bool(columns):
        error(
            "USAGE_ERROR",
            "Use --csv PATH with --column FIELD or --field FIELD HEADING.",
            exit_code=EXIT_USAGE,
        )
    if len(set(columns)) != len(columns):
        error("USAGE_ERROR", "Choose each CSV column only once.", exit_code=EXIT_USAGE)
    if csv_path:
        source = Path(jobs_path).resolve()
        if source in csv_path.resolve().parents or (
            csv_path.exists() and source.samefile(csv_path)
        ):
            error(
                "USAGE_ERROR",
                "Choose a schedule file separate from the job.",
                exit_code=EXIT_USAGE,
            )
    try:
        job, interviews, _ = load_assignment_schedule(jobs_path)
        remaining = _unassigned_rows(job, unassigned)
        with ExitStack() as stack:
            writer = None
            if csv_path:
                temporary = stack.enter_context(private_output(csv_path))
                stream = stack.enter_context(
                    temporary.open("w", encoding="utf-8", newline="")
                )
                writer = csv.writer(stream)
                writer.writerow(headings)
            data = _summarize(
                interviews, group_by, unique_by, expect_interviews, columns, writer, remaining
            )
        if csv_path:
            data["saved"] = {
                "path": str(csv_path),
                "rows": data["planned_interviews"],
                "columns": list(columns),
                **({"headings": list(headings)} if named_fields else {}),
            }
        output(data)
    except OSError as exc:
        error("IO_ERROR", str(exc), exit_code=EXIT_ERROR)
    except Exception as exc:
        error(
            "VALIDATION_ERROR",
            str(exc),
            suggestion="Check the saved job and the names of the assignment fields.",
            exit_code=EXIT_VALIDATION,
        )
