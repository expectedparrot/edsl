"""Report recorded question outcomes from a Results file."""

from collections import Counter

import click

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_USAGE,
    error,
    jsonable,
    load_results_object,
    output,
)


def _outcome(row, question):
    from edsl.results.completion_summary import _answer_present

    from edsl.results.exposure_order import recorded_exposure

    presented = recorded_exposure(row, question)["presented"]
    answer = (row.get("answer") or {}).get(question)
    raw = row.get("raw_model_response") or {}
    metadata = raw.get(f"{question}_response_metadata") or {}
    metadata = metadata if isinstance(metadata, dict) else {}
    failure = metadata.get("failure")
    failure_details = failure if isinstance(failure, dict) else {}
    task = metadata.get("task_status")
    validated = (row.get("validated_dict") or {}).get(f"{question}_validated")
    comment = (row.get("comments_dict") or {}).get(f"{question}_comment")
    if task == "blocked":
        status = "blocked"
    elif failure or task == "failed":
        status = "failed"
    elif task == "skipped":
        status = "skipped"
    elif (
        task is None
        and validated is False
        and answer is None
        and raw.get(f"{question}_raw_model_response") is None
        and metadata.get("provider_calls_attempted") in (0, None)
        and (row.get("comments_dict") or {}).get(f"{question}_comment")
        in ("Question skipped.", "Task was skipped.")
    ):
        status = "skipped"
    elif task is None and answer is None and isinstance(comment, str) and comment.startswith("Task failed with exception:"):
        status = "failed"
    elif (
        task is None and answer is None and validated is not True
        and presented is False
        and raw.get(f"{question}_raw_model_response") is None
        and metadata.get("provider_calls_attempted") in (0, None)
    ):
        status = "skipped"
    elif validated is False:
        # The validation flag alone does not identify a cause.
        status = "unvalidated"
    elif _answer_present(answer):
        status = "answered"
    else:
        status = "unknown"
    return {
        "question": question,
        "status": status,
        "presented": presented,
        "has_answer": _answer_present(answer),
        "answer": answer,
        "validated": validated,
        "task_status": task,
        "failure_stage": failure_details.get("stage"),
        "failure_code": failure_details.get("code"),
        "failure_message": _failure_message(failure_details, comment, status, answer),
        "provider_calls_attempted": metadata.get("provider_calls_attempted"),
    }


def _failure_message(failure, comment, status, answer):
    """Return the recorded reason. Local runs and older files keep it in the comment.

    Next to an answer, the comment is the model's own and explains nothing.
    """
    message = failure.get("message")
    if not message and answer is None and status in ("failed", "unvalidated"):
        message = comment
    return str(message)[:500] if message else None


def recorded_questions(results):
    available_questions = dict.fromkeys(
        getattr(results.survey, "question_names", [])
    )
    for row in results:
        available_questions.update(dict.fromkeys(row.get("answer") or {}))
        available_questions.update(dict.fromkeys((row.get("randomization") or {}).get("exposure_events") or {}))
        for key in row.get("validated_dict") or {}:
            if key.endswith("_validated"):
                available_questions[key.removesuffix("_validated")] = None
        for key in row.get("raw_model_response") or {}:
            if key.endswith("_question_presented"):
                available_questions[key.removesuffix("_question_presented")] = None
            if key.endswith("_response_metadata"):
                available_questions[key.removesuffix("_response_metadata")] = None
    return available_questions


def _interview_failures(row, questions):
    failures = []
    for name in questions:
        other = _outcome(row, name)
        if other["status"] == "failed":
            failures.append(
                {
                    key: other[key]
                    for key in ("question", "failure_stage", "failure_code")
                }
            )
    return failures


@click.command()
@click.argument("file_path", required=False, type=click.Path(exists=True))
@click.option(
    "--file",
    "file_option",
    type=click.Path(exists=True),
    help="Results file, as an alternative to FILE_PATH.",
)
@click.option(
    "--question",
    "questions",
    multiple=True,
    help="Limit to a question. Repeat to select several.",
)
@click.option(
    "--column",
    "columns",
    multiple=True,
    help="Include a qualified Results column, e.g. scenario.visit.",
)
@click.option("--offset", default=0, type=click.IntRange(min=0), show_default=True)
@click.option("--limit", default=20, type=click.IntRange(min=1), show_default=True)
def outcomes(file_path, file_option, questions, columns, offset, limit):
    """Explain answered, skipped, blocked, failed, unvalidated, or unknown responses.

    Reads saved task evidence. An unknown outcome means the file cannot explain
    the blank. Counts and failure reasons cover all selected questions before
    pagination.

    \b
    ep results outcomes pilot.ep --column scenario.visit
    ep results outcomes pilot.ep --question rating --column answer.collected
    """
    try:
        if (file_path is None) == (file_option is None):
            error(
                "USAGE_ERROR",
                "Provide one Results file, either positionally or with --file.",
                exit_code=EXIT_USAGE,
            )
        results = load_results_object(file_path or file_option, sync_coop=False)
        available_questions = recorded_questions(results)
        selected = list(dict.fromkeys(questions)) or list(available_questions)
        unknown = [q for q in selected if q not in available_questions]
        if unknown:
            error(
                "USAGE_ERROR",
                f"Unknown question(s): {', '.join(unknown)}.",
                suggestion=f"Available questions: {', '.join(available_questions)}.",
                exit_code=EXIT_USAGE,
            )
        if columns:
            missing = set(columns) - set(results.columns)
            if missing:
                error(
                    "USAGE_ERROR",
                    f"Unknown column(s): {', '.join(sorted(missing))}.",
                    suggestion="Use ep results columns --file FILE to list qualified names.",
                    exit_code=EXIT_USAGE,
                )

        column_paths = {name: name.split(".", 1) for name in columns}
        counts = Counter()
        reasons = Counter()
        rows = []
        unknown_calls = False
        total = 0
        for index, row in enumerate(results):
            failures = None
            for question in selected:
                item = _outcome(row, question)
                counts[item["status"]] += 1
                if item["status"] == "failed" or item["failure_message"]:
                    reasons[item["failure_message"]] += 1
                total += 1
                if total <= offset or len(rows) >= limit:
                    continue
                item["row_index"] = index
                unknown_calls |= item["provider_calls_attempted"] is None
                if item["status"] == "blocked":
                    if failures is None:
                        failures = _interview_failures(row, available_questions)
                    item["other_failures_in_interview"] = failures
                if columns:
                    fields = row.sub_dicts
                    item["columns"] = {
                        column: fields.get(namespace, {}).get(key)
                        for column, (namespace, key) in column_paths.items()
                    }
                rows.append(item)
        warnings = []
        if unknown_calls:
            warnings.append(
                {
                    "code": "UNKNOWN_PROVIDER_CALL_COUNT",
                    "message": "A null provider_calls_attempted means the saved file lacks a count. "
                    "Only a recorded zero establishes that no provider call was attempted.",
                }
            )
        output(
            {
                "outcome_counts": dict(counts),
                "failure_reasons": [
                    {"message": message, "count": count}
                    for message, count in reasons.most_common(10)
                ],
                "total": total,
                "offset": offset,
                "returned": len(rows),
                "rows": jsonable(rows),
            },
            warnings=warnings,
        )
    except SystemExit:
        raise
    except Exception as exc:
        error(
            "RESULTS_OUTCOMES_ERROR",
            str(exc),
            suggestion="Check the saved Results file.",
            exit_code=EXIT_ERROR,
        )
