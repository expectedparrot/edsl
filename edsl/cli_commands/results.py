"""Results commands for the EDSL CLI."""

from __future__ import annotations

import csv
import io
import json
import sys
from functools import wraps
from pathlib import Path

import click
from edsl._persona_aliases import stored_column_name

from .results_csv import csv_cell, write_csv
from edsl.cli_shared import EXIT_ERROR, EXIT_USAGE, EXIT_VALIDATION, error, jsonable, load_any_object, load_results_object, output, private_output, write_json_rows


def _validate_sheet_name(name):
    if (not name.strip() or len(name) > 31 or any(c in name for c in "[]:*?/\\")
            or name.startswith("'") or name.endswith("'") or name.casefold() == "history"
            or any(ord(c) < 32 for c in name)):
        error(
            "USAGE_ERROR", f"Invalid Excel worksheet name {name!r}.",
            "Use a nonblank name up to 31 characters with no control characters, "
            "brackets, colons, asterisks, question marks, slashes, or leading or trailing "
            "apostrophe. Excel reserves the name History.", exit_code=EXIT_USAGE,
        )


def _sheet_titles(results, filtered, field):
    if stored_column_name(field) not in results.columns:
        error("USAGE_ERROR", f"Unknown worksheet grouping column: {field}.",
              "Use a fully qualified column from ep results columns.", exit_code=EXIT_USAGE)
    values = filtered.select(field).to_list() if filtered else []
    return _titles_from_values(values, field)


def _titles_from_values(values, field):
    titles = []
    seen = {}
    for row, value in enumerate(values, 1):
        if not isinstance(value, (str, int, float)):
            error("USAGE_ERROR", f"Row {row} has no scalar worksheet name in {field}.",
                  "Choose a text or numeric grouping field, or filter the affected rows.",
                  exit_code=EXIT_USAGE)
        name = str(value)
        key = name.lower()
        identity = (type(value), name)
        if key not in seen:
            _validate_sheet_name(name)
            seen[key] = identity
        elif seen[key] != identity:
            error("USAGE_ERROR", f"Distinct values in {field} give the same Excel tab name: {name!r}.",
                  "Use a grouping column with distinct names, ignoring case.", exit_code=EXIT_USAGE)
        titles.append(name)
    return titles


class _ExportFieldOption(click.Option):
    """Append a (column, label) pair to the same ordered selections as --column."""

    def type_cast_value(self, ctx, value):
        # Click already parsed the pairs. The shared destination also contains
        # plain --column strings, so casting every entry as a pair would fail.
        return value


def _export_labels(columns, headers):
    """Map selected source columns to the requested output names."""
    labels = {}
    for column, label in headers:
        if column not in columns:
            error(
                "USAGE_ERROR",
                f"Header refers to an unselected column: {column}.",
                "Use the full column name from ep results columns and include it in the export.",
                exit_code=EXIT_USAGE,
            )
        if not label.strip() or column in labels:
            error(
                "USAGE_ERROR",
                f"Expected one nonblank header for {column}.",
                "Pass --header COLUMN LABEL once per column you want to relabel.",
                exit_code=EXIT_USAGE,
            )
        labels[column] = label
    return labels


def _write_csv_rows(stream, fields, rows):
    writer = csv.DictWriter(stream, fieldnames=fields)
    writer.writeheader()
    for row_number, row in enumerate(rows, start=1):
        cells = {field: csv_cell(value, field, row_number) for field, value in row.items()}
        writer.writerow(cells)


def _write_question_costs(path, grouped, report_column):
    fields = ["question", *(f"{status}_{metric}" for status in ("fresh", "cached", "unknown")
                             for metric in ("recorded_usd", "priced", "unpriced"))]
    layout = report_column or [(field, field) for field in fields]
    headings = [heading.strip() for _, heading in layout]
    if (any(field not in fields for field, _ in layout) or not all(headings)
            or len(set(headings)) != len(headings)):
        error("USAGE_ERROR", f"Choose fields from {fields} and give each a distinct nonblank heading.",
              exit_code=EXIT_USAGE)
    path.parent.mkdir(parents=True, exist_ok=True)
    with private_output(path) as temporary, temporary.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(headings)
        for question, groups in grouped.items():
            row = {"question": question}
            for status, metrics in groups.items():
                row.update({f"{status}_{metric}": format(value, ".15g") if metric == "recorded_usd" else value
                            for metric, value in metrics.items()})
            writer.writerow([row[field] for field, _ in layout])
    return {"path": str(path), "row_count": len(grouped), "columns": headings}


def _bounded(value, text_chars: int):
    """Return a compact JSON-safe scalar suitable for agent context."""
    value = jsonable(value)
    if isinstance(value, str) and len(value) > text_chars:
        return value[: text_chars - 1] + "…"
    if isinstance(value, (dict, list)):
        rendered = str(value)
        return rendered[: text_chars - 1] + "…" if len(rendered) > text_chars else value
    return value


_JSON_TYPES = {
    str: "string", int: "number", float: "number", bool: "boolean",
    dict: "object", list: "array", type(None): "null",
}


def _category_key(value):
    """Keep full JSON values distinct, independent of display limits and object key order."""
    return json.dumps(jsonable(value), sort_keys=True, ensure_ascii=False, default=str)


def _category_preview(key, text_chars):
    value = json.loads(key)
    label = str(value)
    preview = {"value_type": _JSON_TYPES[type(value)]}
    if len(label) > text_chars:
        # Labels such as policy options often share a long preamble.
        left = text_chars // 2
        right = text_chars - left - 1
        label = label[:left] + "…" + label[-right:]
        preview["value_truncated"] = True
    return {**preview, "value": label}


def _segment_summary(rows, fields, numeric_columns, max_values, text_chars):
    groups = {}
    for row in rows:
        key = tuple(_category_key(row[field]) for field in fields)
        if key not in groups:
            groups[key] = {"count": 0, "values": {column: [] for column in numeric_columns}}
        bucket = groups[key]
        bucket["count"] += 1
        for column in numeric_columns:
            value = row[column]
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                bucket["values"][column].append(float(value))

    summaries = []
    for key, bucket in sorted(groups.items())[:max_values]:
        labels = {field: _category_preview(value, text_chars) for field, value in zip(fields, key)}
        label = labels[fields[0]] if len(fields) == 1 else {"dimensions": labels}
        summaries.append({
            **label,
            "count": bucket["count"],
            "numeric_counts": {column: len(values) for column, values in bucket["values"].items()},
            "means": {
                column: round(sum(values) / len(values), 4)
                for column, values in bucket["values"].items() if values
            },
        })
    return {
        "group_by": fields[0] if len(fields) == 1 else list(fields),
        "groups": summaries,
        "groups_truncated": len(groups) - len(summaries),
    }


def _review(
    results_obj, *, max_rows: int, max_columns: int, max_values: int,
    text_chars: int, requested_columns=(), group_by=(),
):
    columns = sorted(results_obj.columns)
    group_by = tuple(dict.fromkeys(group_by))
    if len(group_by) > 2:
        error("USAGE_ERROR", "Review supports at most two grouping columns.",
              "Use one or two distinct --group-by fields.", exit_code=EXIT_USAGE)
    unknown = [field for field in group_by if stored_column_name(field) not in columns]
    if unknown:
        error("USAGE_ERROR", f"Unknown grouping columns: {', '.join(unknown)}.",
              "Run ep results columns --file FILE to see the qualified names.", exit_code=EXIT_USAGE)
    if requested_columns:
        dataset = results_obj.select(*requested_columns)
        preferred = list(dict.fromkeys(dataset.keys()))
        selected = preferred[:max_columns]
        rows = dataset.select(*selected).to_dicts(remove_prefix=False)
    else:
        preferred = [
            column for prefix in ("answer.", "agent.", "scenario.", "model.")
            for column in columns if column.startswith(prefix)
        ]
        selected = preferred[:max_columns]
        rows = results_obj.select(*selected).to_dicts(remove_prefix=False) if selected else []
    missingness = []
    for column in selected:
        missing = sum(row.get(column) is None for row in rows)
        if missing:
            missingness.append({"column": column, "missing": missing, "rate": round(missing / max(1, len(rows)), 4)})

    distributions = []
    numeric_summaries = []
    text_samples = []
    for column in (column for column in selected if column.startswith("answer.")):
        counts = {}
        numeric = []
        text_values = []
        for row in rows:
            value = row.get(column)
            if value is None:
                continue
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                numeric.append(float(value))
            elif isinstance(value, str):
                text_values.append(_bounded(value, text_chars))
            key = _category_key(value)
            counts[key] = counts.get(key, 0) + 1
        ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        distributions.append(
            {
                "column": column,
                "unique": len(counts),
                "top_values": [
                    {**_category_preview(key, text_chars), "count": count}
                    for key, count in ranked[:max_values]
                ],
                "values_truncated": max(0, len(ranked) - max_values),
            }
        )
        if numeric:
            numeric_summaries.append({
                "column": column,
                "count": len(numeric),
                "mean": round(sum(numeric) / len(numeric), 4),
                "min": min(numeric),
                "max": max(numeric),
            })
        if text_values:
            text_samples.append({
                "column": column,
                "samples": text_values[:max_values],
                "samples_truncated": max(0, len(text_values) - max_values),
            })

    segment_summaries = []
    joint_segment = {}
    if group_by:
        numeric_columns = [item["column"] for item in numeric_summaries]
        fields = list(dict.fromkeys([*group_by, *numeric_columns]))
        segment_rows = results_obj.select(*fields).to_dicts(remove_prefix=False)
        for column in group_by:
            segment_summaries.append(_segment_summary(
                segment_rows, (column,), numeric_columns, max_values, text_chars
            ))
        if len(group_by) == 2:
            joint_segment["joint_segment_summary"] = _segment_summary(
                segment_rows, group_by, numeric_columns, max_values, text_chars
            )

    sample = [
        {column: _bounded(row.get(column), text_chars) for column in selected}
        for row in rows[:max_rows]
    ]
    try:
        from edsl.results.cost_reconciliation import recorded_costs

        cost = recorded_costs(results_obj)["actual_cost_usd"]
    except Exception:
        cost = None
    return {
        "result_count": len(results_obj),
        "selected_columns": selected,
        "columns_truncated": max(0, len(preferred) - len(selected)),
        "missingness": missingness,
        "answer_distributions": distributions,
        "numeric_summaries": numeric_summaries,
        "text_samples": text_samples,
        "segment_summaries": segment_summaries,
        **joint_segment,
        "representative_rows": sample,
        "cost": cost,
        "bounds": {
            "max_rows": max_rows, "max_columns": max_columns,
            "max_values": max_values, "text_chars": text_chars,
        },
    }


def _survey_differences(expected, recorded):
    # Compare their JSON representation: e.g. serialized page bounds can be lists
    # or tuples depending on which file format carried the identical instrument.
    expected_data, recorded_data = (
        json.loads(json.dumps(survey.to_dict(add_edsl_version=False)))
        for survey in (expected, recorded)
    )

    # Job and Results archives may restore Pydantic model properties in different
    # orders. JSON Schema treats the list of required property names as a set.
    for data in (expected_data, recorded_data):
        for question in data["questions"]:
            schema = question.get("pydantic_model_schema")
            if isinstance(schema, dict) and isinstance(schema.get("required"), list):
                schema["required"].sort()

    def changed_fields(a, b):
        return sorted(
            key for key in a.keys() | b.keys()
            if key not in a or key not in b
            or json.dumps(a[key], sort_keys=True) != json.dumps(b[key], sort_keys=True)
        )

    sections = changed_fields(expected_data, recorded_data)
    if not sections:
        return {}
    wanted, found = (
        {q["question_name"]: q for q in data["questions"] if "question_name" in q}
        for data in (expected_data, recorded_data)
    )
    changed = []
    for name in sorted(wanted.keys() & found.keys()):
        fields = changed_fields(wanted[name], found[name])
        if fields:
            changed.append({
                "question": name,
                "differences": {
                    field: {
                        side: _bounded(question[field], 600)
                        for side, question in (("expected", wanted[name]), ("recorded", found[name]))
                        if field in question
                    }
                    for field in fields
                },
            })
    return {
        "different_survey_fields": sections,
        "missing_questions": sorted(wanted.keys() - found.keys()),
        "extra_questions": sorted(found.keys() - wanted.keys()),
        "changed_questions": changed,
    }


def _results_input(*, check_exists=True):
    # columns and select use the Results loader's stdin and missing-file handling.
    path_type = click.Path(exists=check_exists)

    def decorate(command):
        @click.argument("file_path", required=False, type=path_type)
        @click.option("--file", "file_options", multiple=True, type=path_type,
                      help="Results input file. Can also be given as a positional argument.")
        @wraps(command)
        def with_input(file_path, file_options, **kwargs):
            paths = (*file_options, file_path) if file_path is not None else file_options
            if not paths:
                # Match the CLI's standard missing-argument error and usage hint.
                ctx = click.get_current_context()
                command_path = "ep" + ctx.command_path.removeprefix(ctx.find_root().command_path)
                error(
                    "USAGE_ERROR",
                    "Missing argument 'FILE_PATH'. Pass one Results file as an argument or with --file.",
                    f"Run '{command_path} --help' for usage.",
                    exit_code=EXIT_USAGE,
                )
            if len(paths) > 1:
                error(
                    "USAGE_ERROR",
                    "Received multiple Results input files.",
                    "Pass one file as a positional argument or with --file.",
                    exit_code=EXIT_USAGE,
                )
            return command(file_path=paths[0], **kwargs)

        return with_input

    return decorate


def register(results_group: click.Group) -> None:
    from .results_pretest import diagnostics, scale

    results_group.add_command(diagnostics)
    results_group.add_command(scale)

    from .results_rake import rake

    results_group.add_command(rake)
    from .results_rate import results_rate

    results_group.add_command(results_rate)

    from .results_analysis import agreement, classification, score, weights

    for command in (agreement, classification, score, weights):
        results_group.add_command(command)

    from .results_outcomes import outcomes

    results_group.add_command(outcomes)

    from .interview_turns import interview_turns

    results_group.add_command(interview_turns)

    from .results_event_summary import event_summary

    results_group.add_command(event_summary)

    from .results_sql import results_sql

    results_group.add_command(results_sql)

    from .results_assignments import check_assignments

    results_group.add_command(check_assignments)

    @results_group.command("check-survey")
    @click.argument("results_paths", metavar="RESULTS_FILE...", required=True, nargs=-1,
                    type=click.Path(exists=True))
    @click.option("--against", required=True, type=click.Path(exists=True),
                  help="Expected instrument in a local Survey, Jobs, or Results file.")
    def check_survey(results_paths, against):
        """Compare the recorded survey in each Results file with one reference.

        ep results check-survey pilot.ep web.ep --against approved.ep

        Compare stored definitions, including questions, instructions, rules and
        memory. For templated questions, inspect the accompanying scenario values
        or recorded prompts to establish the actual offer in each study.
        """
        from edsl import Jobs, Results, Survey

        try:
            reference = load_any_object(against, preview=True)
            expected = reference.survey if isinstance(reference, (Jobs, Results)) else reference
            if expected is None and isinstance(reference, (Jobs, Results)):
                error("MISSING_SURVEY", f"{against} has no stored survey definition.",
                      suggestion="Choose a reference file with a saved questionnaire.", exit_code=EXIT_VALIDATION)
            if not isinstance(expected, Survey):
                error("UNSUPPORTED_OBJECT", f"Expected a Survey, Jobs, or Results reference in {against}.",
                      exit_code=EXIT_USAGE)

            comparisons = []
            for path in results_paths:
                recorded = load_any_object(path, preview=True)
                if not isinstance(recorded, Results):
                    error("UNSUPPORTED_OBJECT", f"Expected Results in {path}.", exit_code=EXIT_USAGE)
                if recorded.survey is None:
                    error("MISSING_SURVEY", f"{path} has no stored survey definition.",
                          suggestion="Inspect saved question_text columns or prompts for individual records.",
                          exit_code=EXIT_VALIDATION)
                differences = _survey_differences(expected, recorded.survey)
                comparisons.append({
                    "results_path": path, "expected_path": against, "survey_matches": not differences,
                    **(differences or {"question_count": len(recorded.survey.questions)}),
                })

            mismatches = sum(not comparison["survey_matches"] for comparison in comparisons)
            if mismatches:
                message = (f"The survey in {results_paths[0]} differs from the instrument in {against}."
                           if len(comparisons) == 1 else
                           f"{mismatches} of {len(comparisons)} recorded surveys differ from {against}.")
                error("SURVEY_MISMATCH", message, details=comparisons, exit_code=EXIT_VALIDATION,
                      suggestion="Use each results_path and survey_matches value to identify the matching files. Review changed questions before comparing responses.")
            if len(comparisons) == 1:
                output(comparisons[0])
            else:
                output({"expected_path": against, "survey_matches": True, "comparisons": comparisons})
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)

    @results_group.command("columns")
    @_results_input(check_exists=False)
    def results_columns(file_path):
        """List available columns in a Results file.

        \b
        Examples:
          ep results columns results.ep
          ep results columns --file results.json
        """
        try:
            results_obj = load_results_object(file_path)
            output({"columns": sorted(results_obj.columns)})
        except Exception as e:
            error("VALIDATION_ERROR", f"Failed to load Results: {e}", exit_code=EXIT_ERROR)

    @results_group.command("select")
    @_results_input(check_exists=False)
    @click.option("--column", multiple=True, help="Column to select. Repeat for multiple: --column answer.q0 --column agent.age")
    @click.option("--filter", "-f", "filter_expr", default=None, help="Filter expression.")
    @click.option("--order_by", default=None, help="Sort by column.")
    @click.option("--csv", "as_csv", is_flag=True, default=False, help="Output as CSV.")
    @click.option("--limit", default=None, type=int, help="Max rows.")
    @click.option("--ref", help="Read a saved revision of a local Results .ep file. Find its commit with ep log.")
    def results_select(file_path, column, filter_expr, order_by, as_csv, limit, ref):
        """Extract columns from a Results file with optional filtering.

        \b
        Examples:
          ep results select results.ep --column answer.q0
          ep results select --file results.ep --column answer.q0 --column agent.age --limit 10
          ep results select --file results.ep --filter "agent.age > 30" --order_by answer.q0
          ep results select --file results.ep --column answer.q0 --csv

        For item completion by wave, compute from exposure metadata and answers on the same rows.
        See ep skills show edsl-results-validation --reference references/item-completion.md.
        """
        try:
            results_obj = load_results_object(file_path, ref=ref)
        except Exception as e:
            error("VALIDATION_ERROR", f"Failed to load Results: {e}", exit_code=EXIT_ERROR)

        try:
            dataset = _select_dataset(results_obj, column, filter_expr, order_by)
            rows = dataset.to_dicts(remove_prefix=False)

            if limit and limit > 0:
                rows = rows[:limit]

            if as_csv:
                buffer = io.StringIO(newline="")
                _write_csv_rows(buffer, list(dict.fromkeys(dataset.keys())), rows)
                sys.stdout.write(buffer.getvalue())
                return

            warnings = []
            source_columns = {stored_column_name(key) for key in dataset.keys()}
            if ("agent.agent_name" in source_columns and "agent.name" not in source_columns
                    and any(row.agent.name is None for row in results_obj)):
                warnings.append("This file contains unnamed agents. agent.agent_name includes generated display labels. Select agent.name for saved names and nulls.")
            output({"data": rows}, warnings=warnings)

        except SystemExit:
            raise
        except Exception as e:
            error("RUN_ERROR", f"Query failed: {e}", exit_code=EXIT_ERROR)

    @results_group.command("head")
    @_results_input()
    @click.option("--column", multiple=True, help="Column to include. Repeat for multiple columns.")
    @click.option("--filter", "-f", "filter_expr", default=None, help="Filter expression.")
    @click.option("--rows", "--limit", default=5, type=int, show_default=True, help="Number of rows.")
    def results_head(file_path, column, filter_expr, rows):
        """Return the first rows from a Results file.

        \b
        Examples:
          ep results head results.ep
          ep results head results.ep --rows 10
          ep results head results.ep --column answer.q0 --column model.model
          ep results head results.ep --filter "scenario.topic == 'AI'"
        """
        try:
            results_obj = load_results_object(file_path)
            dataset = _select_dataset(results_obj, column, filter_expr, None)
            output({"data": dataset.to_dicts(remove_prefix=False)[: max(0, rows)]})
        except SystemExit:
            raise
        except Exception as e:
            error("RUN_ERROR", f"Query failed: {e}", exit_code=EXIT_ERROR)

    @results_group.command("export", short_help="Export to CSV, Excel (--sheet-by), JSON, JSON Lines, SQLite, DuckDB or offline HTML.")
    @_results_input()
    @click.option("--column", "selections", multiple=True, type=click.UNPROCESSED, metavar="COLUMN",
                  help="Include a column with its saved name. Mix with --field in the desired order.")
    @click.option("--long", "long_rows", is_flag=True, help="Write one row per saved question answer. Select question_name, question_type, answer and exact interview fields.")
    @click.option("--question-type", "types", multiple=True, help="With --long, include this type of question. Repeat for several types.")
    @click.option("--answered-only", is_flag=True, help="With --long, omit null and blank text. Preserve all other answers verbatim.")
    @click.option("--filter", "-f", "filter_expr", default=None, help="Filter expression.")
    @click.option("--limit", type=click.IntRange(min=0), help="Maximum rows to export after filtering, in input order.")
    @click.option("--format", "export_format", type=click.Choice(["csv", "json", "jsonl", "ndjson", "xlsx", "sqlite", "duckdb", "html"]), help="Defaults to the matching output extension, or CSV otherwise.")
    @click.option("--field", "selections", cls=_ExportFieldOption, expose_value=False,
                  multiple=True, nargs=2, metavar="COLUMN NAME",
                  help="Include a column under the given output name. Repeat for each renamed column.")
    @click.option("--header", "headers", multiple=True, nargs=2, metavar="COLUMN LABEL",
                  help="Rename an already selected column. Takes both its source name and its output label.")
    @click.option("--count-by", metavar="HEADER", help="Count the CSV rows for each value of an output header (top 20 in receipt).")
    @click.option("--sheet-by", metavar="COLUMN", help="Write one Excel tab per distinct value in this field, preserving row order within each tab.")
    @click.option("--sheet-name", help="Excel worksheet tab name (default: Results).")
    @click.option("--output", "-o", "output_path", required=True, help="Destination CSV, JSON, JSON Lines or Excel workbook. Choose a new path for .sqlite, .duckdb or offline .html.")
    @click.option("--ref", help="Export a saved revision of a local Results .ep file. Find its commit with ep log.")
    def results_export(file_path, selections, long_rows, types, answered_only, filter_expr, limit, export_format, headers, sheet_name, sheet_by, output_path, ref, count_by):
        """Export selected Results rows to a file.

        HTML embeds an interactive SQLite explorer in one offline file.
        Anyone with the file can read the entire embedded database.
        Use --column to restrict sensitive data before sharing.

        SQLite and DuckDB write interviews and a child table for each list.
        Join answer__tags._parent_id to interviews._id and order by _index.
        Query rankings, selections, allocations, matrix_responses and
        interview_turns directly. Join questions by question_id for wording.
        The default includes agents, scenarios, models, answers, prompts,
        raw replies, validations, exceptions and inference_calls. These may
        contain sensitive data. Use --column to restrict fields before sharing.
        DuckDB requires the duckdb Python package.

        For one row per checkbox selection, rank or matrix entry, use
        ep results sql --help. It includes a query that keeps selected items
        even if their follow-up rating is missing.

        \b
        Examples:
          ep results export visits.ep -o visits.csv --field scenario.store Location --column answer.score --field agent.shift Shift
          ep results export results.ep --field scenario.site site --count-by site -o sites.csv
          ep results export results.ep --output results.csv
          ep results export results.ep --column 'answer.*' -o survey.html
          ep results export results.ep --column agent.name --column answer.tags -o tags.sqlite
          ep results export visits.ep --long --question-type free_text --answered-only --field scenario.ticket ticket --field question_name question --field answer response -o coding.csv
          ep results export results.ep --column answer.q0 --column agent.age --output answers.csv
          ep results export results.ep --filter "agent.age > 30" --format json --output filtered.json
          ep results export results.ep --filter "answer.share == 'Yes'" --field answer.q0 reply --output partner.ndjson
          ep results export results.ep --column answer.q0 --header answer.q0 Rating --sheet-name Feedback --output responses.xlsx
        """
        try:
            if (types or answered_only) and not long_rows:
                error("USAGE_ERROR", "--question-type and --answered-only apply to --long exports.",
                      suggestion="Add --long to export individual question answers.", exit_code=EXIT_USAGE)
            column = []
            named_fields = []
            for selection in selections:
                if isinstance(selection, tuple):
                    source, label = selection
                    column.append(source)
                    named_fields.append((source, label))
                else:
                    column.append(selection)
            headers = (*named_fields, *headers)
            path = Path(output_path)
            if path.resolve().is_relative_to(Path(file_path).resolve()):
                error("USAGE_ERROR", "The output must be separate from the input Results.",
                      "Choose a different destination path.", exit_code=EXIT_USAGE)
            if export_format is None:
                suffix = path.suffix.lower().lstrip(".")
                export_format = suffix if suffix in {"csv", "json", "jsonl", "ndjson", "xlsx", "sqlite", "duckdb", "html"} else "csv"
            if count_by is not None and export_format != "csv":
                error("USAGE_ERROR", "--count-by requires CSV output.", exit_code=EXIT_USAGE)
            if export_format == "ndjson":
                export_format = "jsonl"
            if (sheet_name is not None or sheet_by is not None) and export_format != "xlsx":
                error("USAGE_ERROR", "--sheet-name and --sheet-by apply to Excel workbooks.",
                      "Use an .xlsx destination or --format xlsx.", exit_code=EXIT_USAGE)
            results_obj = load_results_object(file_path, sync_coop=False, ref=ref)
            if sheet_name is not None and sheet_by is not None:
                error("USAGE_ERROR", "Choose either --sheet-name or --sheet-by.", exit_code=EXIT_USAGE)
            filtered = results_obj.filter(filter_expr) if filter_expr else results_obj
            if export_format in {"sqlite", "duckdb", "html"}:
                from edsl.results.explorer import export_explorer
                from edsl.results.relational import export_database
                from edsl.results.relational_views import VIEW_NAMES

                if long_rows or headers:
                    error("USAGE_ERROR", "Database exports do not support --long, --field or --header.",
                          "Use --column to select the fields to normalize.", exit_code=EXIT_USAGE)
                if limit is not None and limit < len(filtered):
                    filtered = filtered[:limit]
                subset = filtered if len(filtered) < len(results_obj) else None
                try:
                    if export_format == "html":
                        counts = export_explorer(results_obj, path, columns=column, subset=subset)
                    else:
                        counts = export_database(
                            results_obj, path, columns=column, format=export_format, subset=subset,
                        )
                except ModuleNotFoundError as exc:
                    if exc.name != "duckdb":
                        raise
                    error("MISSING_DEPENDENCY", "DuckDB export requires duckdb.",
                          "Install duckdb in the environment that runs ep, or use .sqlite.",
                          exit_code=EXIT_ERROR)
                output({"path": str(path), "format": export_format,
                        "row_count": counts["interviews"], "tables": counts, "views": list(VIEW_NAMES)})
                return
            if long_rows:
                from .results_answer_rows import answer_dataset

                dataset, sheet_values = answer_dataset(
                    results_obj, filtered, column, types, answered_only, limit, sheet_by
                )
            else:
                dataset = results_obj.select(*column).head(0) if not filtered and results_obj else filtered.select(*column)
                if limit is not None:
                    dataset = dataset.head(limit)
            labels = _export_labels(dataset.keys(), headers)
            fields = list(dict.fromkeys(dataset.keys()))
            names = [labels.get(field, field) for field in fields]
            if len(set(names)) != len(names):
                error("USAGE_ERROR", "Two selected fields have the same output name.",
                      "Give each field a unique output label.", exit_code=EXIT_USAGE)
            path.parent.mkdir(parents=True, exist_ok=True)
            if export_format == "xlsx":
                from edsl.dataset.file_exports import ExcelExport

                if sheet_name is not None:
                    _validate_sheet_name(sheet_name)
                titles = None
                if sheet_by is not None:
                    if long_rows:
                        titles = _titles_from_values(sheet_values, sheet_by)
                    else:
                        titles = _sheet_titles(results_obj, filtered, sheet_by)[:limit]
                try:
                    exporter = ExcelExport(dataset, pretty_labels=labels, sheet_name=sheet_name)
                    workbook = exporter.format_data(literal_strings=True, sheet_titles=titles)
                except ModuleNotFoundError as exc:
                    if exc.name != "openpyxl":
                        raise
                    error("MISSING_DEPENDENCY", "Excel export requires openpyxl.",
                          "Install openpyxl in the environment that runs ep, or use a .csv output path.",
                          exit_code=EXIT_ERROR)
                with private_output(path) as temporary:
                    temporary.write_bytes(workbook)
            else:
                values = ([row[field] for field in fields] for row in dataset.iter_dicts(remove_prefix=False))
                if export_format == "csv":
                    csv_receipt = write_csv(path, names, values, count_by)
                else:
                    rows = (dict(zip(names, row)) for row in values)
                    if export_format == "jsonl":
                        with private_output(path) as temporary:
                            write_json_rows(temporary, rows, lines=True)
                    else:
                        path.write_text(json.dumps(list(rows), indent=2, default=str), encoding="utf-8")
            report = {"path": str(path), "format": export_format}
            report.update(csv_receipt if export_format == "csv" else {"row_count": len(dataset)})
            if export_format == "jsonl" or (headers and export_format != "xlsx"):
                report["headers"] = names
            if sheet_by is not None:
                from collections import Counter
                report["sheet_rows"] = dict(Counter(titles)) or {"Results": 0}
                report["headers"] = exporter.header
            output(report)
        except SystemExit:
            raise
        except Exception as e:
            error("RUN_ERROR", f"Export failed: {e}", exit_code=EXIT_ERROR)

    @results_group.command("summary")
    @_results_input()
    def results_summary(file_path):
        """Summarize a Results file.

        \b
        Examples:
          ep results summary results.ep
          ep results summary results.json
        """
        try:
            results_obj = load_results_object(file_path)
            columns = sorted(results_obj.columns)
            output(
                {
                    "result_count": len(results_obj),
                    "completion": results_obj.completion_summary(),
                    "column_count": len(columns),
                    "columns": columns,
                    "answer_columns": [c for c in columns if c.startswith("answer.")],
                    "scenario_columns": [
                        c for c in columns if c.startswith("scenario.")
                    ],
                    "agent_columns": [c for c in columns if c.startswith("agent.")],
                    "model_columns": [c for c in columns if c.startswith("model.")],
                }
            )
        except SystemExit:
            raise
        except Exception as e:
            error("RUN_ERROR", f"Summary failed: {e}", exit_code=EXIT_ERROR)

    @results_group.command("review", short_help="Compare group means by one or two fields and count distinct answers.")
    @_results_input()
    @click.option(
        "--column", "requested_columns", multiple=True,
        help="Column to review. Repeat for multiple columns.",
    )
    @click.option("--rows", "max_rows", default=3, type=click.IntRange(1, 10), show_default=True)
    @click.option(
        "--columns", "max_columns", default=24, type=click.IntRange(1, 50),
        show_default=True, help="Maximum number of columns returned.",
    )
    @click.option("--values", "max_values", default=8, type=click.IntRange(1, 20), show_default=True)
    @click.option("--text-chars", default=240, type=click.IntRange(40, 500), show_default=True)
    @click.option(
        "--group-by", multiple=True,
        help="Group counts and numeric means by a field. Supply two fields for separate and joint breakdowns.",
    )
    @click.option("--ref", help="Read a saved revision of a local Results .ep file. Find its commit with ep log.")
    def results_review(
        file_path, requested_columns, max_rows, max_columns, max_values, text_chars,
        group_by, ref,
    ):
        """Return bounded, agent-oriented diagnostics for a Results file.

        \b
        Includes compact schema, missingness, answer distributions, representative
        rows, and actual cost. Counts use full values before display limits apply.
        A segment's count includes every row. numeric_counts gives the number
        of numeric replies included in each mean.

        \b
        Examples:
          ep results review results.ep
          ep results review results.ep --column answer.q0 --column agent.age
          ep results review pilot.ep --column answer.wait --group-by scenario.period --group-by scenario.visit_type
        """
        try:
            results_obj = load_results_object(file_path, ref=ref)
            output(_review(
                results_obj, max_rows=max_rows, max_columns=max_columns,
                max_values=max_values, text_chars=text_chars,
                requested_columns=requested_columns,
                group_by=group_by,
            ))
        except SystemExit:
            raise
        except Exception as e:
            error("RUN_ERROR", f"Review failed: {e}", exit_code=EXIT_ERROR)

    from .results_sample import sample

    results_group.add_command(sample)

    @results_group.command("values")
    @_results_input()
    @click.option("--column", required=True, multiple=True, callback=_require_one_column,
                  help="One column to extract, e.g. answer.q0. For multiple columns use ep results select.")
    @click.option("--filter", "-f", "filter_expr", default=None, help="Filter expression.")
    @click.option("--limit", default=None, type=int, help="Max values.")
    def results_values(file_path, column, filter_expr, limit):
        """Return values from one Results column.

        \b
        Examples:
          ep results values results.ep --column answer.q0
          ep results values results.ep --column agent.age --limit 25
          ep results values results.ep --column answer.q0 --filter "scenario.topic == 'AI'"
        """
        try:
            results_obj = load_results_object(file_path)
            resolved, values = _column_values(results_obj, column, filter_expr)
            if limit and limit > 0:
                values = values[:limit]
            output({"column": column, "resolved_column": resolved, "values": values, "count": len(values)})
        except SystemExit:
            raise
        except Exception as e:
            error("RUN_ERROR", f"Value extraction failed: {e}", exit_code=EXIT_ERROR)

    @results_group.command("first")
    @_results_input()
    @click.option("--column", required=True, multiple=True, callback=_require_one_column,
                  help="One column to extract, e.g. answer.q0. For multiple columns use ep results select.")
    @click.option("--filter", "-f", "filter_expr", default=None, help="Filter expression.")
    def results_first(file_path, column, filter_expr):
        """Return the first value from one Results column.

        \b
        Examples:
          ep results first results.ep --column answer.q0
          ep results first results.ep --column answer.q0 --filter "agent.age > 30"
        """
        try:
            results_obj = load_results_object(file_path)
            resolved, values = _column_values(results_obj, column, filter_expr)
            value = values[0] if values else None
            output(
                {
                    "column": column,
                    "resolved_column": resolved,
                    "value": value,
                    "row": {resolved: value} if values else None,
                    "found": bool(values),
                }
            )
        except SystemExit:
            raise
        except Exception as e:
            error("RUN_ERROR", f"First-value extraction failed: {e}", exit_code=EXIT_ERROR)

    from .results_exposure import exposure

    results_group.add_command(exposure)

    @results_group.command("cost")
    @_results_input()
    @click.option("--issue-limit", type=click.IntRange(min=0), default=10, show_default=True,
                  help="Maximum number of responses with missing prices or unknown cache status to list.")
    @click.option("--by-question", is_flag=True, help="Break down recorded prices and reply counts for each question.")
    @click.option("--output", "-o", "output_path", type=click.Path(path_type=Path), help="Write the per-question breakdown to CSV.")
    @click.option("--report-column", multiple=True, nargs=2, metavar="FIELD HEADING",
                  help="Select and rename a CSV field. Use question, or fresh/cached/unknown followed by "
                       "_recorded_usd, _priced or _unpriced. Repeat in output order.")
    def results_cost(file_path, issue_limit, by_question, output_path, report_column):
        """Show fresh, cached and unclassified model costs overall or by question.

        \b
        Examples:
          ep inspect source-results.json --save results.ep
          ep results cost results.ep --issue-limit 20
          ep results cost results.ep --by-question --output costs.csv --report-column question Question --report-column fresh_recorded_usd "Known new USD"
          ep costs log --output costs.jsonl --actual-from results.ep
        """
        try:
            import math
            from edsl.results.cost_reconciliation import recorded_costs
            from edsl.results.job_cost_calculator import JobCostCalculator

            if report_column and not output_path:
                error("USAGE_ERROR", "Supply --output FILE.csv to label the per-question report.", exit_code=EXIT_USAGE)
            if output_path and (output_path.suffix.lower() != ".csv" or output_path.resolve() == Path(file_path).resolve()):
                error("USAGE_ERROR", "Choose a separate .csv file for --output.", exit_code=EXIT_USAGE)
            results_obj = load_results_object(file_path, sync_coop=False)
            evidence = JobCostCalculator(results_obj).recorded_cost_evidence(
                issue_limit, by_question=by_question or output_path is not None
            )
            report = recorded_costs(results_obj)
            cost = results_obj.compute_job_cost()
            messages = []
            if report["actual_cost_usd"] is None:
                message = "The saved responses establish only a subtotal. Consult the original run accounting for a total."
                if report["unknown_cache_status_calls"]:
                    message = (
                        f"{report['unknown_cache_status_calls']} responses lack a cache-hit flag. "
                        f"Their recorded prices total ${report['known_value_unknown_cache_status_usd']:.6f} "
                        f"with {report['unpriced_unknown_cache_status_calls']} unpriced. "
                        "Those amounts cannot be assigned to cache hits or new charges from this file. "
                        "Leave the actual total unknown."
                    )
                messages.append(message)
            if evidence["issue_count"] or evidence["rows_without_evidence"]:
                messages.append(
                    "The legacy cost field assumes missing cache flags are fresh and sums numeric prices. "
                    "Use by_cache_status for amounts supported by the saved records. "
                    "A missing price is unknown, including for a cache hit."
                )
            warnings = (
                [{"code": "INCOMPLETE_COST_METADATA", "message": " ".join(messages)}] if messages else []
            )
            if output_path:
                evidence["saved"] = _write_question_costs(output_path, evidence.pop("by_question"), report_column)
            output({"cost": cost if math.isfinite(cost) else None, **evidence, **report}, warnings=warnings)
        except SystemExit:
            raise
        except Exception as e:
            error("RUN_ERROR", f"Cost calculation failed: {e}", exit_code=EXIT_ERROR)


def _select_dataset(results_obj, columns, filter_expr, order_by):
    selected = results_obj.filter(filter_expr) if filter_expr else results_obj
    if not selected and results_obj:
        # A filtered Results has no column metadata when no rows match.
        if order_by:
            results_obj.select(order_by)
        return results_obj.select(*columns).head(0)
    if order_by:
        selected = selected.order_by(order_by)
    return selected.select(*columns)


def _require_one_column(ctx, param, columns):
    if len(columns) > 1:
        error(
            "USAGE_ERROR",
            f"Expected a single --column, received {len(columns)}.",
            "For multiple fields use ep results select --file FILE and repeat --column.",
            exit_code=EXIT_USAGE,
        )
    return columns[0]


def _column_values(results_obj, column, filter_expr):
    from edsl.results.exceptions import ResultsColumnNotFoundError

    try:
        dataset = _select_dataset(results_obj, (column,), filter_expr, None)
    except ResultsColumnNotFoundError as exc:
        error(
            "USAGE_ERROR", str(exc),
            "Choose one qualified column, or use ep results select for multiple columns.",
            exit_code=EXIT_USAGE,
        )
    keys = dataset.keys()
    if len(keys) != 1:
        error(
            "USAGE_ERROR",
            f"Column selector {column!r} matched {len(keys)} columns.",
            "Choose one qualified column, or use ep results select for multiple columns.",
            exit_code=EXIT_USAGE,
        )
    return keys[0], dataset.to_list()
