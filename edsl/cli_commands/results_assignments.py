"""Check saved Results against the interview assignments planned in a Jobs file."""

import csv
import json
from collections import Counter, defaultdict
from itertools import islice
from pathlib import Path

import click

from edsl.cli_shared import EXIT_USAGE, EXIT_VALIDATION, error, load_any_object, output, private_output
from .job_prompt_preview import assigned_interviews
from .job_variants import field_value


def _columns(specs):
    columns = {}
    for spec in specs:
        field, separator, label = spec.partition("=")
        field = field.strip()
        heading = label.strip() if separator else field
        if field == "iteration":
            field = "iteration.iteration"
        if field in columns or not field or not heading:
            raise ValueError(
                f"Expected a distinct FIELD or FIELD=HEADING, got {spec!r}."
            )
        columns[field] = heading
    columns.setdefault("iteration.iteration", "iteration")
    headings = [heading.casefold() for heading in columns.values()]
    if len(set(headings + ["planned", "received"])) != len(headings) + 2:
        raise ValueError(
            "Use unique headings. The counts are named planned and received."
        )
    return columns


def _counts(rows, fields, *, saved):
    counts = Counter()
    for row in rows:
        iteration = row["iteration"] if saved else row.iteration
        values = [
            iteration if field == "iteration.iteration" else field_value(row, field)
            for field in fields
        ]
        # A JSON key preserves field types and compares nested values independently of key order.
        counts[
            json.dumps(values, sort_keys=True, ensure_ascii=False, allow_nan=False)
        ] += 1
    return counts


_COMPONENTS = ("agent", "scenario", "model")


def _signature(value):
    # Keep JSON types distinct (in Python True == 1) and ignore mapping order.
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sample(value):
    if isinstance(value, (dict, list)):
        return {"type": type(value).__name__, "length": len(value)}
    return value[:120] + "…" if isinstance(value, str) and len(value) > 120 else value


def _expected(job, iterations):
    plan = job.assignment_plan
    policy = job.treatment_assignment
    if iterations is None:
        iterations = (
            policy.planned_iterations if policy else job.run_config.parameters.n
        )
    counts = Counter()
    if policy:
        policy.validate_for_job(job, iterations=iterations)
        # A treatment schedule chooses exactly one scenario per agent/model/wave.
        for a, agent in enumerate(job.agents):
            for m in range(len(job.models)):
                for wave in range(iterations):
                    treatment = policy.realize(a, agent, m, wave)
                    counts[a, treatment.scenario_index, m, wave] += 1
    else:
        for assignment in plan.iter_indices():
            for wave in range(iterations):
                counts[(*assignment, wave)] += 1
    return counts, iterations


def _definition(obj, component):
    record = obj.to_dict(add_edsl_version=False)
    if component == "scenario":
        from edsl.scenarios import FileStore

        for key, attachment in obj.items():
            if not isinstance(attachment, FileStore):
                continue
            saved = record[key]
            encoded = saved["base64_string"]
            gcs = (saved.get("external_locations") or {}).get("gcs") or {}
            digest = (gcs.get("content_hash") if encoded == "offloaded"
                      else FileStore._compute_content_hash(encoded))
            if digest:
                # Preserve the filename and other study metadata in the comparison.
                record[key] = {k: v for k, v in saved.items() if k not in ("base64_string", "external_locations")}
                record[key]["content_hash"] = digest
    return record


def _audit(results, job, iterations, allow_test_model, limit):
    expected, iterations = _expected(job, iterations)
    definitions = {
        name: [_definition(obj, name) for obj in getattr(job, name + "s")]
        for name in _COMPONENTS
    }
    by_content = {}
    for name, records in definitions.items():
        lookup = defaultdict(list)
        for i, record in enumerate(records):
            lookup[_signature(record)].append(i)
        by_content[name] = lookup

    def describe(key):
        a, s, m, wave = key
        scenario = definitions["scenario"][s]
        return {
            "indices": dict(zip(_COMPONENTS, (a, s, m))),
            "iteration": wave,
            "agent_name": definitions["agent"][a].get("name"),
            "scenario_sample": {k: _sample(scenario[k]) for k in sorted(scenario)[:4]},
            "model_name": definitions["model"][m].get("model"),
        }

    seen = Counter()
    problems = Counter()
    examples = defaultdict(list)

    def record(kind, detail, count=1):
        problems[kind] += count
        if len(examples[kind]) < limit:
            examples[kind].append(detail)

    for row_index, row in enumerate(results):
        wave = row.get("iteration")
        indices = {} if row.indices is None else row.indices
        if type(wave) is not int or wave < 0 or not isinstance(indices, dict):
            record(
                "unresolved_rows",
                {"row": row_index, "reason": "Invalid iteration or component indices."},
            )
            continue

        positions = []
        changes = {}
        for name in _COMPONENTS:
            actual = _definition(getattr(row, name), name)
            signature = _signature(actual)
            substituted = (
                name == "model"
                and allow_test_model
                and actual.get("inference_service") == "test"
            )
            idx = indices.get(name)
            if idx is None:
                candidates = (
                    range(len(definitions[name]))
                    if substituted
                    else by_content[name].get(signature, [])
                )
                if len(candidates) != 1:
                    record(
                        "unresolved_rows",
                        {
                            "row": row_index,
                            "component": name,
                            "reason": "Missing index and no unique matching job component.",
                            "candidate_count": len(candidates),
                        },
                    )
                    break
                idx = candidates[0]
            if type(idx) is not int or not 0 <= idx < len(definitions[name]):
                record(
                    "unresolved_rows",
                    {
                        "row": row_index,
                        "component": name,
                        "reason": "Recorded index is outside the saved job.",
                        "index": idx,
                    },
                )
                break
            positions.append(idx)
            if substituted or idx in by_content[name].get(signature, ()):
                continue
            wanted = definitions[name][idx]
            fields = {}
            for field in sorted(wanted.keys() | actual.keys()):
                if (
                    field not in wanted
                    or field not in actual
                    or _signature(wanted[field]) != _signature(actual[field])
                ):
                    fields[field] = {
                        side: _sample(values[field])
                        for side, values in (("expected", wanted), ("recorded", actual))
                        if field in values
                    }
            changes[name] = fields
        else:
            key = (*positions, wave)
            seen[key] += 1
            if changes:
                record(
                    "changed_rows",
                    {"row": row_index, **describe(key), "fields": changes},
                )

    for key, count in (expected - seen).items():
        record(
            "missing",
            {
                **describe(key),
                "expected_count": expected[key],
                "recorded_count": seen[key],
            },
            count,
        )
    for key, count in (seen - expected).items():
        kind = "duplicate" if key in expected else "unexpected"
        record(
            kind,
            {
                **describe(key),
                "expected_count": expected[key],
                "recorded_count": seen[key],
            },
            count,
        )

    return {
        "matches": not problems,
        "iterations": iterations,
        "planned_rows": sum(expected.values()),
        "allow_test_model": allow_test_model,
        "recorded_rows": len(results),
        "counts": dict(problems),
        "examples": dict(examples),
        "example_limit_per_category": limit,
    }


@click.command(
    "check-assignments",
    short_help="Compare delivered interviews with the planned assignments, including iterations.",
)
@click.argument("results_path", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--against",
    "--jobs",
    "jobs_path",
    required=True,
    type=click.Path(exists=True, path_type=Path),
    help="Saved local Jobs file defining the intended assignments.",
)
@click.option(
    "--by",
    multiple=True,
    metavar="FIELD[=HEADING]",
    help="Count planned and received interviews by this field instead of auditing every assignment slot. Repeat for agent, scenario and model identifiers. Use FIELD=HEADING to match a CSV template, including --by iteration=round for the automatic iteration column.",
)
@click.option(
    "--iterations",
    "-n",
    type=click.IntRange(min=1),
    help="Iterations in the intended run. Defaults to the saved schedule or job setting.",
)
@click.option(
    "--allow-test-model",
    is_flag=True,
    help="Allow the local test model in place of the assigned model for a scripted rehearsal. Not used with --by.",
)
@click.option(
    "--output",
    "-o",
    "csv_path",
    type=click.Path(dir_okay=False, path_type=Path),
    help="With --by, write every exception to CSV, including planned and received counts. A match produces a header-only file. A mismatch writes the CSV and exits 5.",
)
@click.option(
    "--limit",
    type=click.IntRange(min=0),
    default=None,
    help="Maximum examples in the JSON receipt: per problem category (default 10), or exception rows with --by (default 20). Counts include all rows.",
)
def check_assignments(results_path, jobs_path, by, iterations, allow_test_model, csv_path, limit):
    """Compare saved Results with the assignments planned in a Jobs file.

    By default, compare every saved respondent, scenario, model and iteration
    with the job plan. Row order is immaterial. Stored indices identify the job
    slots and the record must match the assigned component's content. Older rows
    without indices can be identified if their content matches a unique slot.

    With --by, compare planned and received counts for the selected fields and
    iteration instead. Add scenario.material, for example, to detect a change in
    the item shown at a site.

    Exit 5 for discrepancies or insufficient evidence. This checks coverage,
    independently of answer quality.

    \b
    ep results check-assignments responses.ep --against study.ep --iterations 2
    ep results check-assignments responses.ep --against study.ep -n 2 --by agent.name --by scenario.site --by scenario.material --by model.model
    ep results check-assignments responses.ep --against study.ep -n 2 --by agent.name=respondent --by scenario.site=site --by iteration=round -o exceptions.csv
    """
    if by:
        if allow_test_model:
            error("USAGE_ERROR", "--allow-test-model applies to the full assignment audit without --by.",
                  exit_code=EXIT_USAGE)
        _check_selected_fields(results_path, jobs_path, by, iterations, csv_path,
                               20 if limit is None else limit)
    else:
        if csv_path:
            error("USAGE_ERROR", "--output requires --by.",
                  suggestion="Choose the fields to count with --by FIELD.", exit_code=EXIT_USAGE)
        _check_slots(results_path, jobs_path, iterations, allow_test_model,
                     10 if limit is None else limit)


def _check_slots(results_path, against, iterations, allow_test_model, limit):
    from edsl import Jobs, Results

    try:
        results = load_any_object(str(results_path), preview=True)
        job = load_any_object(str(against), preview=True)
        if not isinstance(results, Results) or not isinstance(job, Jobs):
            error(
                "USAGE_ERROR",
                "Supply a Results file and --against a Jobs file.",
                exit_code=EXIT_USAGE,
            )
        report = _audit(results, job, iterations, allow_test_model, limit)
    except SystemExit:
        raise
    except Exception as exc:
        error(
            "VALIDATION_ERROR",
            str(exc),
            suggestion="Check the input packages and intended iteration count.",
            exit_code=EXIT_VALIDATION,
        )
    if not report["matches"]:
        error(
            "ASSIGNMENT_MISMATCH",
            "Saved results did not verify every planned assignment.",
            suggestion="Inspect counts and examples for missing, repeated, changed or unresolved rows.",
            details=[report],
            exit_code=EXIT_VALIDATION,
        )
    output(report)


def _check_selected_fields(results_path, jobs_path, by, iterations, csv_path, limit):
    from edsl.cli_shared import load_results_object
    from .results import _bounded

    try:
        columns = _columns(by)
    except ValueError as exc:
        error("USAGE_ERROR", str(exc), exit_code=EXIT_USAGE)
    if csv_path:
        target = csv_path.resolve()
        if target.suffix.lower() != ".csv" or any(
            source.resolve() in (target, *target.parents)
            for source in (jobs_path, results_path)
        ):
            error(
                "USAGE_ERROR",
                "Choose a separate .csv file outside the input packages.",
                exit_code=EXIT_USAGE,
            )
    try:
        _, interviews, _ = assigned_interviews(str(jobs_path), iterations=iterations)
        expected = _counts(interviews, columns, saved=False)
        received = _counts(
            load_results_object(str(results_path), sync_coop=False), columns, saved=True
        )
        missing = expected - received
        extra = received - expected
        keys = sorted(missing.keys() | extra.keys())

        def differences():
            for key in keys:
                yield {
                    **dict(zip(columns.values(), json.loads(key))),
                    "planned": expected[key],
                    "received": received[key],
                }

        if csv_path:
            with private_output(csv_path) as temporary, temporary.open(
                "w", newline="", encoding="utf-8"
            ) as stream:
                writer = csv.DictWriter(
                    stream, fieldnames=[*columns.values(), "planned", "received"]
                )
                writer.writeheader()
                for row in differences():
                    writer.writerow(
                        {
                            k: (
                                json.dumps(v, ensure_ascii=False)
                                if isinstance(v, (list, dict))
                                else v
                            )
                            for k, v in row.items()
                        }
                    )
        data = {
            "matches_selected_fields": not keys,
            "compared_fields": list(columns),
            "planned": sum(expected.values()),
            "received": sum(received.values()),
            "missing": sum(missing.values()),
            "extra": sum(extra.values()),
            "mismatched_keys": len(keys),
            "examples": [
                {k: _bounded(v, 240) for k, v in row.items()}
                for row in islice(differences(), limit)
            ],
            "examples_truncated": max(0, len(keys) - limit),
        }
        if csv_path:
            data["csv_path"] = str(csv_path)
            data["csv_columns"] = [*columns.values(), "planned", "received"]
    except Exception as exc:
        error(
            "VALIDATION_ERROR",
            str(exc),
            suggestion="Check the Jobs, Results, iteration count and selected assignment fields.",
            exit_code=EXIT_VALIDATION,
        )
    if keys:
        error(
            "ASSIGNMENT_MISMATCH",
            f"Found {len(keys)} assignment keys with different counts."
            + (f" Wrote all exceptions to {csv_path}." if csv_path else ""),
            suggestion="Review the planned and received counts for each exception.",
            details=[data],
            exit_code=EXIT_VALIDATION,
        )
    output(data)
