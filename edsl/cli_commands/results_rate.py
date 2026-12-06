"""Calculate a response percentage with its denominator from saved Results."""

import csv
import json
import shlex
from math import isfinite
from pathlib import Path

import click
from edsl._persona_aliases import stored_column_name

from edsl.cli_shared import (
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    load_results_object,
    output,
    private_output,
)


_CHOICE_TYPES = {"multiple_choice", "checkbox", "yes_no", "likert_five", "linear_scale", "dropdown", "top_k"}


def _response_weight(raw, column, row_number):
    try:
        if raw is None or isinstance(raw, bool):
            raise ValueError
        weight = float(raw)
        if not isfinite(weight) or weight < 0:
            raise ValueError
    except (ValueError, TypeError, OverflowError):
        raise ValueError(
            f"Invalid weight in {column} on filtered result row {row_number}. "
            "Every row in the percentage denominator needs a finite, nonnegative numeric weight."
        ) from None
    return weight


def _survey_options(results, column):
    """Read the authored menu, including choices nobody selected."""
    survey = results.survey
    question = survey.question_names_to_questions().get(column.removeprefix("answer.")) if survey is not None else None
    if question is None or question.question_type not in _CHOICE_TYPES:
        raise ValueError(
            f"{column} needs a saved single-choice or checkbox question with a fixed menu. "
            "Pass explicit --value or --value-json targets for other answers."
        )
    options = question.question_options
    if not isinstance(options, list) or not options:
        raise ValueError(f"{column} has no fixed list of options in the saved questionnaire.")
    for option in options:
        if not isinstance(option, (str, int, float, bool)) or (
            isinstance(option, float) and not isfinite(option)
        ):
            raise ValueError(f"{column} has a non-scalar or non-finite option.")
        if isinstance(option, str) and any(mark in option for mark in ("{{", "{%", "{#")):
            raise ValueError(f"{column} has templated options that depend on the interview. Pass explicit targets with --value or --value-json.")
    if len({(isinstance(option, bool), option) for option in options}) != len(options):
        raise ValueError(f"{column} repeats a choice in the saved survey.")
    return options


def _recorded_menu(record, question):
    """Read either a human display record or a captured model prompt menu."""
    from edsl.results.exposure_order import recorded_exposure

    shown = recorded_exposure(record, question)["presented"]
    attributes = (record.get("question_to_attributes") or {}).get(question) or {}
    captured = (attributes.get("presentation") or {}).get("version") == 1
    if shown is False or (shown is not True and not captured):
        return None
    provenance = record.get("randomization") or {}
    menus = provenance.get("presented_options") or {}
    if question in menus:
        return menus[question]
    if captured:
        return attributes.get("question_options")
    return None


def offered_rate_command(results, path):
    """Give inspect one runnable example for a menu recorded in this file."""
    survey = results.survey
    if survey is None:
        return None
    questions = [q.question_name for q in survey.questions if q.question_type in _CHOICE_TYPES]
    if not questions:
        return None
    for row in results:
        for question in questions:
            menu = _recorded_menu(row, question)
            if not isinstance(menu, list) or not menu:
                continue
            column = f"answer.{question}"
            try:
                _survey_options(results, column)
                target = ["--all-options"]
            except ValueError:
                first = menu[0]
                if not isinstance(first, (str, int, float, bool)) or isinstance(first, float) and not isfinite(first):
                    continue
                target = ["--value-json", json.dumps(first)]
            return shlex.join(["ep", "results", "rate", path, "--column", column, *target, "--among-offered"])
    return None


def _choice_keys(choices, context, *, coded=False):
    if any(isinstance(v, (dict, list)) for v in choices):
        raise ValueError(f"{context} contains structured answers. Choose a scalar answer or a flat list of choices.")
    return {str(v) if coded else (isinstance(v, bool), v) for v in choices}


def _response_rates(
    results, column, group_by, values, filter_expr, weight=None, *,
    all_options=False, base_field="answered",
):
    from edsl.results.completion_summary import _answer_present

    among_offered = base_field == "offered"
    question = column.removeprefix("answer.")
    columns = list(dict.fromkeys([*group_by, column]))
    if weight is not None and weight not in columns:
        columns.append(weight)
    available = set(results.columns)
    if results.survey is not None:
        available.update(f"answer.{name}" for name in results.survey.question_names)
    unknown = [name for name in columns if stored_column_name(name) not in available]
    if unknown:
        raise ValueError(
            f"Unknown Results columns: {unknown}. Use ep results columns --file to see qualified names."
        )

    # Coded choice answers are decoded to text by the question, even when
    # authored options are numeric. Keep the authored values in the report,
    # but compare menus and answers using that saved representation.
    saved_question = results.survey.question_names_to_questions().get(question) if results.survey else None
    coded = all_options and bool(getattr(saved_question, "use_code", False))
    keys = [str(v) if coded else (isinstance(v, bool), v) for v in values]
    if len(set(keys)) != len(keys):
        raise ValueError(f"{column} has options that decode to the same saved answer.")
    targets = {key: i for i, key in enumerate(keys)}

    def new_group(labels):
        return {
            **dict(zip(group_by, labels)),
            "total": 0,
            "answered": 0,
            "matched": [0] * len(values),
            **({"eligible": 0, "offered": [0] * len(values)} if among_offered else {}),
            **({"matched_weight": [0.0] * len(values)} if weight else {}),
            **({base_field + "_weight": 0.0} if weight and not among_offered else {}),
            **({"offered_weight": [0.0] * len(values)} if weight and among_offered else {}),
        }

    groups = {} if group_by else {(): new_group(())}
    selected = results.filter(filter_expr) if filter_expr else results
    parts = {name: stored_column_name(name).split(".", 1) for name in columns}
    for row_number, record in enumerate(selected, start=1):
        fields = record.sub_dicts
        row = {
            name: fields[namespace].get(key) for name, (namespace, key) in parts.items()
        }
        labels = [row[name] for name in group_by]
        if any(isinstance(label, (list, dict)) for label in labels):
            raise ValueError(
                "Group by scalar fields such as a branch, model or condition."
            )
        # Python treats True and 1 as the same key. Keep distinct JSON categories.
        key = tuple((isinstance(label, bool), label) for label in labels)
        if key not in groups:
            groups[key] = new_group(labels)
        counts = groups[key]
        counts["total"] += 1
        answer = row[column]
        if answer is not None:
            counts["answered"] += 1
        elif base_field != "total":
            continue
        if among_offered:
            menu = _recorded_menu(record, question)
            if menu is None or not _answer_present(answer):
                continue
            if not isinstance(menu, list):
                raise ValueError(f"Expected a recorded option list for {column} on filtered row {row_number}.")
            offered = _choice_keys(menu, f"Recorded menu on filtered row {row_number}", coded=coded)
            if any(v is None or isinstance(v, float) and not isfinite(v) for v in menu):
                raise ValueError(f"Invalid option in recorded menu for {column} on filtered row {row_number}.")
            if all_options and offered.difference(targets):
                raise ValueError(f"Filtered result row {row_number} offered choices outside the saved options for {column}.")
            counts["eligible"] += 1

        amount = _response_weight(row[weight], weight, row_number) if weight else None
        if among_offered:
            for choice_key in offered.intersection(targets):
                index = targets[choice_key]
                counts["offered"][index] += 1
                if weight:
                    counts["offered_weight"][index] += amount
                    if not isfinite(counts["offered_weight"][index]):
                        raise ValueError(f"Total of {weight} exceeds the supported numeric range.")
        elif weight:
            counts[base_field + "_weight"] += amount
            if not isfinite(counts[base_field + "_weight"]):
                raise ValueError(f"Total of {weight} exceeds the supported numeric range.")

        if answer is None:
            continue
        choices = answer if isinstance(answer, list) else [answer]
        choice_keys = _choice_keys(choices, column, coded=coded)
        if among_offered and choice_keys.difference(offered):
            raise ValueError(f"Filtered result row {row_number} selected a choice outside its recorded menu for {column}.")
        for choice_key in choice_keys:
            index = targets.get(choice_key)
            if index is None and all_options:
                raise ValueError(
                    f"Filtered result row {row_number} contains a selection outside the saved "
                    f"options for {column}. Inspect the saved survey and recorded choices."
                )
            if index is not None:
                counts["matched"][index] += 1
                if weight:
                    counts["matched_weight"][index] += amount

    rows = []
    for counts in groups.values():
        for i, value in enumerate(values):
            row = {**counts, "matched": counts["matched"][i]}
            if all_options or len(values) > 1:
                row["value"] = value
            if among_offered:
                row["offered"] = counts["offered"][i]
                if weight:
                    row["offered_weight"] = counts["offered_weight"][i]
            if weight:
                row["matched_weight"] = counts["matched_weight"][i]
                matched, base = row["matched_weight"], row[base_field + "_weight"]
            else:
                matched, base = row["matched"], row[base_field]
            row["percent"] = (matched / base) * 100 if base else None
            rows.append(row)
    return rows


def response_rates(results, column, group_by, value, filter_expr, weight=None):
    return _response_rates(results, column, group_by, [value], filter_expr, weight)


@click.command(
    "rate",
    short_help="Report choice rates among replies, filtered rows, or people offered each choice.",
)
@click.argument("file_path", type=click.Path(exists=True))
@click.option(
    "--column",
    required=True,
    metavar="ANSWER_COLUMN",
    help="Qualified answer column, e.g. answer.approved.",
)
@click.option(
    "--denominator",
    type=click.Choice(["answered", "filtered"]),
    help="Use non-null answers (default) or every row remaining after --filter, including skipped answers.",
)
@click.option("--among-offered", is_flag=True, help="Use each choice’s recorded offers to answering respondents as its denominator. Report eligible and excluded row counts.")
@click.option("--all-options", is_flag=True, help="Report every option defined by the saved question, including choices nobody selected.")
@click.option(
    "--value",
    multiple=True, help="Match a literal answer or checkbox label. Repeat to report several options together.",
)
@click.option("--value-json", multiple=True, help="Match a typed scalar such as 0 or false. Repeat for multiple values.")
@click.option(
    "--group-by",
    multiple=True,
    metavar="COLUMN",
    help="Return rates by this qualified field. Repeat for joint groups.",
)
@click.option(
    "--weight",
    metavar="COLUMN",
    help="Weight rows in the selected denominator by a qualified numeric column, e.g. agent.survey_weight. Keep raw counts.",
)
@click.option(
    "--filter", "filter_expr", help="Filter result rows before computing rates."
)
@click.option(
    "--output",
    "-o",
    "output_path",
    type=click.Path(path_type=Path),
    help="Save all groups as a CSV instead of printing rows.",
)
@click.option(
    "--report-column",
    multiple=True,
    nargs=2,
    metavar="FIELD HEADING",
    help="Write this field under this CSV heading. Repeat in output order. Fields are the group columns, value (for multiple targets or --all-options), total, answered, matched, and percent. With --among-offered, offered is the headcount who saw this choice. With --weight, use matched_weight and answered_weight, total_weight (filtered), or offered_weight.",
)
def results_rate(
    file_path,
    column,
    all_options,
    among_offered,
    denominator,
    value,
    value_json,
    group_by,
    weight,
    filter_expr,
    output_path,
    report_column,
):
    """Report how many rows match each choice and their share of the selected denominator.

    Use --all-options for every choice on the saved questionnaire, or repeat
    --value for one report row per requested choice and group. With --output,
    use --report-column value Choice to name the choice column.

    Each result row counts once. For checkbox answers, match if the label is
    selected. An empty list is an answered row with no selections. With --weight,
    percent is the share of the selected denominator's weight that matched.
    A zero base has no percent.

    Use --denominator filtered when eligible respondents who skip the question
    should count in the base. Define eligibility and interview iteration with
    --filter. Without a filter, all saved rows count. Export total (or
    total_weight with --weight) for that base.

    For a different menu per respondent, add --among-offered. A row needs a
    recorded display, submitted answer, and recorded menu. Only respondents
    offered the choice count in its denominator. Empty checkbox submissions
    qualify. Use --report-column offered "People offered" to export the
    per-choice headcount. The receipt gives eligible_rows and excluded_rows
    for the entire filtered sample. A choice with zero offers has no percentage.

    To rename columns, pass the stored field and its new heading as two arguments
    to each --report-column. The field for a group is its qualified column name.

    \b
    Example:
      ep results rate poll.ep --column answer.topic --all-options --group-by scenario.region --output topics.csv --report-column scenario.region Region --report-column value Topic --report-column matched Count --report-column percent Share
    """
    if among_offered and denominator is not None:
        error("USAGE_ERROR", "Choose either --denominator or --among-offered.", exit_code=EXIT_USAGE)
    if among_offered:
        denominator = "offered"
    elif denominator is None:
        denominator = "answered"
    base_field = "total" if denominator == "filtered" else denominator

    if all_options and (value or value_json):
        error("USAGE_ERROR", "Choose --all-options or explicit --value/--value-json targets.", exit_code=EXIT_USAGE)
    if not (all_options or value or value_json):
        counts = shlex.join(["ep", "results", "review", file_path, "--column", column])
        # Review summarizes the whole file. Do not suggest it for a filtered subset.
        suggestion = "Use --value LABEL for a text answer or --value-json for a number or boolean, or --all-options for the saved question’s full menu."
        if not filter_expr and not weight:
            suggestion += (
                f" To see overall answer counts across the file, run {counts}."
            )
        error(
            "USAGE_ERROR",
            "Choose an answer to calculate its response rate.",
            suggestion,
            EXIT_USAGE,
        )
    if value and value_json:
        error(
            "USAGE_ERROR",
            "Use either --value TEXT or --value-json JSON throughout the command.",
            exit_code=EXIT_USAGE,
        )
    if not column.startswith("answer.") or len(set(group_by)) != len(group_by):
        error(
            "USAGE_ERROR",
            "Use an answer.* column and distinct --group-by fields.",
            exit_code=EXIT_USAGE,
        )
    if output_path and (
        output_path.suffix.lower() != ".csv"
        or output_path.resolve() == Path(file_path).resolve()
    ):
        error(
            "USAGE_ERROR",
            "Choose a separate .csv file for --output.",
            exit_code=EXIT_USAGE,
        )
    values = list(value)
    for literal in value_json:
        try:
            parsed = json.loads(literal)
        except ValueError:
            error("USAGE_ERROR", "Expected a JSON scalar for --value-json.", exit_code=EXIT_USAGE)
        if parsed is None or isinstance(parsed, (list, dict)) or (isinstance(parsed, float) and not isfinite(parsed)):
            error("USAGE_ERROR", "Choose a text, finite numeric or boolean answer value.", exit_code=EXIT_USAGE)
        values.append(parsed)
    if len({(isinstance(v, bool), v) for v in values}) != len(values):
        error("USAGE_ERROR", "Each requested answer value must be distinct.", exit_code=EXIT_USAGE)
    fields = list(group_by)
    if all_options or len(values) > 1:
        fields.append("value")
    fields.extend(["total", "answered", "matched", "percent"])
    if among_offered:
        fields.append("offered")
    if weight:
        fields.extend([base_field + "_weight", "matched_weight"])
    requested = report_column or [(field, field) for field in fields]
    if report_column:
        if not output_path:
            error(
                "USAGE_ERROR",
                "Supply --output FILE.csv to label the report columns.",
                exit_code=EXIT_USAGE,
            )
        headings = [label.strip() for _, label in requested]
        if (
            any(key not in fields for key, _ in requested)
            or not all(headings)
            or len(set(headings)) != len(headings)
        ):
            error(
                "USAGE_ERROR",
                f"Choose fields from {fields} and give each output column a distinct nonblank heading.",
                exit_code=EXIT_USAGE,
            )
    try:
        results = load_results_object(file_path)
        if all_options:
            values = _survey_options(results, column)
        rows = _response_rates(
            results, column, group_by, values, filter_expr, weight, all_options=all_options, base_field=base_field
        )
        receipt = {
            "column": column,
            "denominator": denominator,
            **({"values": values} if all_options or len(values) > 1 else {"value": values[0]}),
            "group_by": list(group_by),
            "group_count": len(rows) // len(values),
        }
        group_rows = rows[::len(values)]
        if among_offered:
            eligible = sum(row["eligible"] for row in group_rows)
            receipt.update(eligible_rows=eligible,
                           excluded_rows=sum(row["total"] for row in group_rows) - eligible)
            # Eligibility describes the cohort. Only offers vary by choice.
            for row in rows:
                del row["eligible"]
        if weight:
            receipt["weight"] = weight
        if output_path:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            with private_output(output_path) as temporary, temporary.open(
                "w", newline="", encoding="utf-8"
            ) as stream:
                writer = csv.writer(stream)
                writer.writerow([label for _, label in requested])
                writer.writerows([row[key] for key, _ in requested] for row in rows)
            if not report_column:
                example = shlex.join(["--report-column", fields[0], "First heading",
                                      "--report-column", "percent", "Share"])
                receipt["column_help"] = (
                    "To choose and rename CSV columns, repeat --report-column FIELD HEADING "
                    f"in output order on this command. For example: {example}."
                )
            receipt.update(
                path=str(output_path),
                columns=[heading for _, heading in requested],
                row_count=len(rows),
                result_rows=sum(row["total"] for row in group_rows),
                answered_rows=sum(row["answered"] for row in group_rows),
            )
        else:
            receipt["rows"] = rows
        output(receipt)
    except Exception as exc:
        error(
            "VALIDATION_ERROR",
            str(exc),
            suggestion="Check the Results columns, filter, and destination.",
            exit_code=EXIT_VALIDATION,
        )
