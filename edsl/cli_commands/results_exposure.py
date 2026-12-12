"""Read presentation evidence from stored human and model interviews."""

from itertools import islice

import click

from edsl.cli_shared import EXIT_ERROR, EXIT_USAGE, error, load_results_object, output


def _option_audit(row, name):
    from edsl.results.exposure_order import recorded_menu

    menu = recorded_menu(row, name)
    answer = (row.get("answer") or {}).get(name)
    trace = ((row.get("randomization") or {}).get("option_orders") or {}).get(name)
    position = None
    if isinstance(menu, list) and answer is not None and menu.count(answer) == 1:
        position = menu.index(answer) + 1
    return {
        "displayed": menu,
        "answer": answer,
        "answer_position": position,
        "order_matches": trace == menu if trace is not None and menu is not None else None,
    }


@click.command()
@click.argument("path", required=False, type=click.Path(exists=True))
@click.option(
    "--file",
    "file_option",
    type=click.Path(exists=True),
    help="Results file. Accepts the same input as the positional path.",
)
@click.option(
    "--question", multiple=True, help="Select questions to compare. Repeat for several."
)
@click.option(
    "--column",
    multiple=True,
    help="Include a qualified Results column such as scenario.session.",
)
@click.option(
    "--options", is_flag=True,
    help="Include recorded choices, answer, one-based answer position and agreement with the saved order trace. Missing evidence yields null.",
)
@click.option("--offset", type=click.IntRange(min=0), default=0, show_default=True)
@click.option("--limit", type=click.IntRange(min=1), default=20, show_default=True)
def exposure(path, file_option, question, column, options, offset, limit):
    """Check which questions were shown and which appeared first.

    first_question is known only when every selected question was shown, has
    a usable start time, and the earliest start is unique. Equal starts share
    a group. Assignment order and model answer completion cannot establish
    presentation order.

    \b
    ep results exposure pilot.ep --question shade --question lights --column scenario.session
    """
    from edsl.results.exposure_order import presentation_order, recorded_exposure

    if (path is None) == (file_option is None):
        error(
            "USAGE_ERROR",
            "Provide one Results file, positionally or with --file.",
            exit_code=EXIT_USAGE,
        )
    try:
        results = load_results_object(path or file_option, sync_coop=False)
        names = dict.fromkeys(getattr(results.survey, "question_names", []))
        derived = set(results.created_columns)
        for row in results:
            names.update(
                dict.fromkeys(
                    (row.get("randomization") or {}).get("exposure_events") or {}
                )
            )
            for name in row.get("answer") or {}:
                raw = row.get("raw_model_response") or {}
                if name not in derived or f"{name}_question_presented" in raw or f"{name}_started_at" in raw:
                    names.setdefault(name)
        selected = list(dict.fromkeys(question)) or list(names)
        missing = [name for name in selected if name not in names]
        if missing:
            error(
                "USAGE_ERROR",
                f"Unknown questions: {', '.join(missing)}.",
                suggestion=f"Available questions: {', '.join(names)}.",
                exit_code=EXIT_USAGE,
            )
        if column and (missing_columns := set(column) - set(results.columns)):
            error(
                "USAGE_ERROR",
                f"Unknown columns: {', '.join(sorted(missing_columns))}.",
                suggestion="List qualified names with ep results columns --file FILE.",
                exit_code=EXIT_USAGE,
            )
        column_paths = {key: key.split(".", 1) for key in column}
        rows = []
        for index, row in enumerate(islice(results, offset, offset + limit), offset):
            record = row.get("randomization") or {}
            observed = {name: recorded_exposure(row, name) for name in selected}
            audit = presentation_order(observed, selected)
            audit["row_index"] = index
            if options:
                audit["options"] = {name: _option_audit(row, name) for name in selected}
            if column_paths:
                fields = row.sub_dicts
                audit["columns"] = {
                    key: fields.get(namespace, {}).get(field)
                    for key, (namespace, field) in column_paths.items()
                }
            if record.get("exposure_order_basis") == "answer_completion_time":
                audit["answer_completion_order"] = [
                    q for q in record.get("exposure_order", []) if q in observed
                ]
            if record.get("planned_question_order"):
                audit["planned_question_order"] = [
                    q for q in record["planned_question_order"] if q in observed
                ]
            rows.append(audit)
        output(
            {
                "questions": selected,
                "total": len(results),
                "offset": offset,
                "returned": len(rows),
                "rows": rows,
            }
        )
    except SystemExit:
        raise
    except Exception as exc:
        error(
            "RESULTS_EXPOSURE_ERROR",
            str(exc),
            suggestion="Check the saved Results file.",
            exit_code=EXIT_ERROR,
        )
