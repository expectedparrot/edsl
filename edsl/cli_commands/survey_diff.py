"""Read-only comparison of saved survey revisions."""

import csv
import shlex
from contextlib import ExitStack
from pathlib import Path
import shutil

import click

from edsl.cli_shared import EXIT_USAGE, EXIT_VALIDATION, error, load_json_object, output, private_output


@click.command(
    "diff", short_help="Compare revisions or check several copies against one saved survey."
)
@click.argument("before_path", type=click.Path(exists=True, path_type=Path))
@click.argument(
    "after_paths", nargs=-1, metavar="[AFTER_PATH ...]", type=click.Path(exists=True, path_type=Path)
)
@click.option(
    "--from-ref",
    help="Starting commit, tag or branch. Defaults to HEAD when comparing packages or the preceding commit for one package.",
)
@click.option(
    "--to-ref", default="HEAD", show_default=True, help="Ending commit, tag or branch."
)
@click.option(
    "--expect-field", "expected_fields", type=(str, str), multiple=True,
    metavar="QUESTION FIELD",
    help="Require exactly these existing question fields to change. Repeat for additional fields. Check the resulting values in changes.",
)
@click.option("--routes", help="Trace the same named sample answers (JSON or file) through both revisions and report each before/after path.")
@click.option("--route-csv", type=click.Path(dir_okay=False, path_type=Path),
              help="Write one CSV row per respondent for a single comparison: route, before, after.")
@click.option("--route-headers", nargs=3, metavar="ROUTE BEFORE AFTER",
              help="Choose the three headings for --route-csv.")
def survey_diff(before_path, after_paths, from_ref, to_ref, expected_fields, routes, route_csv, route_headers):
    """Show what changed in the saved survey definition, including assignment policies.

    Use --routes applicants.json to see which questions each applicant would reach
    in both versions. The file maps route names to dictionaries of sample answers.
    To find a revision by wording or choices, use ep surveys find-revisions.
    With one package compare the selected revision with its first parent.
    With several packages compare each AFTER_PATH against the same BEFORE_PATH.
    Each comparison includes its source path, even when the definitions match.
    No survey execution or cloud access is needed.
    """
    from edsl.surveys.revision_diff import survey_changes

    if route_headers and route_csv is None:
        error("USAGE_ERROR", "--route-headers requires --route-csv.", exit_code=EXIT_USAGE)
    if route_csv is not None:
        if routes is None or len(after_paths) > 1:
            error("USAGE_ERROR", "--route-csv requires --routes and one pair of revisions.", exit_code=EXIT_USAGE)
        headers = route_headers or ("route", "before", "after")
        if not all(h.strip() for h in headers) or len({h.strip().casefold() for h in headers}) != 3:
            error("USAGE_ERROR", "Choose three distinct, nonblank route headers.", exit_code=EXIT_USAGE)
        inputs = [before_path, *after_paths]
        try:
            if Path(routes).is_file():
                inputs.append(Path(routes))
        except OSError:
            pass  # Long inline JSON exceeds filesystem path limits.
        if route_csv.suffix.lower() != ".csv" or any(
            route_csv.resolve().is_relative_to(path.resolve()) for path in inputs
        ):
            error("USAGE_ERROR", "Use a separate .csv outside all inputs.", exit_code=EXIT_USAGE)
    start_ref = from_ref or ("HEAD" if after_paths else to_ref + "^")
    source_path = before_path.resolve()
    comparisons = []
    try:
        definitions = load_json_object(routes) if routes is not None else None
        with ExitStack() as primary:
            tree = _open_tree(source_path, primary)
            before, master = _read_revision(tree, before_path, start_ref)
            if definitions is not None:
                from edsl import Survey

                baseline_survey = Survey.from_dict(master)
            for path in after_paths or (before_path,):
                with ExitStack() as candidate:
                    target = path.resolve()
                    other = tree if target == source_path else _open_tree(target, candidate)
                    after, revision = _read_revision(other, path, to_ref)
                    changes = survey_changes(master, revision)
                    comparison = {"after": after, "changed": bool(changes)}
                    if definitions is None and any(
                        edit.get("element") == "setting" and edit.get("name") == "rule_collection"
                        for edit in changes
                    ) and not any(
                        doc.get("question_sampling") or (doc.get("question_order") or {}).get("blocks")
                        for doc in (master, revision)
                    ):
                        # Surface the runnable path comparison before potentially long rule tables.
                        comparison["route_rehearsal"] = {
                            "description": "To see which questions each respondent reaches, supply a JSON object mapping route names to sample answers.",
                            "command_template": shlex.join([
                                "ep", "surveys", "diff", before["path"], after["path"],
                                "--from-ref", before["commit"], "--to-ref", after["commit"],
                                "--routes", "ANSWERS.json",
                            ]),
                            "csv_option": "To save a spreadsheet, add --route-csv OUTPUT.csv and optionally --route-headers ROUTE BEFORE AFTER.",
                        }
                    comparison["changes"] = changes
                    if definitions is not None:
                        comparison["routes"] = _compare_routes(
                            baseline_survey, Survey.from_dict(revision), before, after, definitions
                        )
                    if expected_fields:
                        comparison["field_check"] = _check_changed_fields(changes, expected_fields)
                    comparisons.append(comparison)
    except Exception as exc:
        error(
            "SURVEY_DIFF_ERROR", str(exc),
            suggestion="Check the packages and refs with ep log. A one-version package has no preceding commit; pass a second package or an explicit --from-ref.",
            exit_code=EXIT_VALIDATION,
        )
    if len(comparisons) == 1:
        data = {"before": before, **comparisons[0]}
    else:
        data = {"before": before, "changed": any(c["changed"] for c in comparisons), "comparisons": comparisons}
    if expected_fields:
        data["expected_fields"] = [
            {"question": name, "field": field} for name, field in sorted(set(expected_fields))
        ]
        failures = sum(not comp["field_check"]["passed"] for comp in comparisons)
        if failures:
            error(
                "VALIDATION_ERROR",
                f"{failures} of {len(comparisons)} survey comparisons differ from the expected set of changed fields.",
                suggestion="Read each field_check for missing or unexpected edits. Inspect the before and after values in changes.",
                details=[data], exit_code=EXIT_VALIDATION,
            )
    if route_csv is not None:
        try:
            with private_output(route_csv) as tmp, tmp.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(headers)
                for route in data["routes"]:
                    writer.writerow([route["name"], " ".join(route["before"]), " ".join(route["after"])])
        except OSError as exc:
            error("WRITE_ERROR", f"Could not write {route_csv}: {exc}")
        data["saved"] = {"path": str(route_csv), "format": "csv", "rows": len(data["routes"])}
    output(data)


def _compare_routes(baseline, candidate, before, after, definitions):
    from .survey_paths import question_routes

    # Identifiers that exist in just one version can still appear on a shared answer sheet.
    names = set(baseline.question_names) | set(candidate.question_names)
    paths = []
    for survey, info in ((baseline, before), (candidate, after)):
        try:
            paths.append(question_routes(survey, definitions, known_names=names))
        except ValueError as exc:
            error(
                "ROUTE_TRACE_FAILED", f"{info['path']} at {info['ref']}: {exc}",
                suggestion="Check the sample answers for this revision.", exit_code=EXIT_VALIDATION,
            )
    old, new = paths
    return [
        {"name": name, "before": old[name], "after": new[name], "changed": old[name] != new[name]}
        for name in definitions
    ]


def _check_changed_fields(changes, expected_fields):
    expected = set(expected_fields)
    seen = set()
    unexpected = []
    for change in changes:
        entry = {key: change[key] for key in ("kind", "element", "name") if key in change}
        if change["kind"] == "changed" and change["element"] == "question":
            name = change["name"]
            fields = set(change["fields"])
            seen.update((name, field) for field in fields)
            extra = sorted(field for field in fields if (name, field) not in expected)
            if not extra:
                continue
            entry["fields"] = extra
        unexpected.append(entry)
    missing = [{"question": name, "field": field} for name, field in sorted(expected - seen)]
    return {"passed": not missing and not unexpected, "missing": missing, "unexpected": unexpected}


def _open_tree(path, stack):
    from edsl.base import git_package as gitpkg

    if path.is_dir():
        return path
    try:
        tree = gitpkg.unpack_package_archive(path, package_suffix=".ep")
    except Exception as exc:
        raise ValueError(f"Could not open {path}: {exc}") from exc
    stack.callback(shutil.rmtree, tree, ignore_errors=True)
    return tree


def _read_revision(tree, path, ref):
    from edsl.base import git_package as gitpkg
    from edsl.surveys.survey_git import _read_survey_dict_at_ref

    try:
        commit = gitpkg.git(tree, "rev-parse", "--verify", "--end-of-options",
                            ref + "^{commit}", capture=True).strip()
        definition = _read_survey_dict_at_ref(tree, commit)
    except Exception as exc:
        raise ValueError(f"Could not read {path} at {ref!r}: {exc}") from exc
    return {"path": str(path), "ref": ref, "commit": commit}, definition
