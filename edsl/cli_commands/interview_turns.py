"""Export verbatim text from one saved QuestionInterview answer per Results row."""

import csv
import json
from pathlib import Path

import click

from edsl.cli_shared import (
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    load_results_object,
    output,
    private_output,
)


def _turns(answer, role):
    if answer is None:
        return
    if isinstance(answer, str):
        answer = json.loads(answer)
    if isinstance(answer, dict):
        answer = [answer]
    if not isinstance(answer, list):
        raise ValueError("expected an ordered interview transcript")
    for number, turn in enumerate(answer, 1):
        if not isinstance(turn, dict) or turn.get("role") not in {
            "respondent",
            "interviewer",
        }:
            raise ValueError(f"turn {number} has no recognized speaker")
        if turn["role"] != role:
            continue
        # Older interviews stored plain text directly on the message.
        if "content" not in turn and isinstance(turn.get("text"), str):
            yield number, turn["text"]
            continue
        blocks = turn.get("content")
        if not isinstance(blocks, list):
            raise ValueError(f"turn {number} has no content list")
        texts = []
        for block in blocks:
            if not isinstance(block, dict) or "type" not in block:
                raise ValueError(f"turn {number} has an invalid content block")
            if block["type"] == "text":
                if not isinstance(block.get("text"), str):
                    raise ValueError(f"turn {number} has a text block without text")
                texts.append(block["text"])
        if texts:
            yield number, "\n".join(texts)


@click.command(
    "interview-turns",
    short_help="Export verbatim participant or interviewer turns to a coding CSV.",
)
@click.argument("results_file", type=click.Path(exists=True, path_type=Path))
@click.option("--question", required=True, help="Saved QuestionInterview name.")
@click.option(
    "--role",
    type=click.Choice(["respondent", "interviewer"]),
    default="respondent",
    show_default=True,
)
@click.option(
    "--id",
    "id_column",
    required=True,
    help="Participant identifier column, for example agent.agent_name.",
)
@click.option(
    "--id-heading",
    default="Participant",
    show_default=True,
    help="Name of the identifier column in the CSV.",
)
@click.option(
    "--output",
    "-o",
    "destination",
    required=True,
    type=click.Path(dir_okay=False, path_type=Path),
)
def interview_turns(results_file, question, role, id_column, id_heading, destination):
    """Write Participant, Turn and Quote in source order. Turn numbers start at
    one and include both speakers. Skipped interviews contribute no rows.
    """
    if (
        destination.suffix.lower() != ".csv"
        or destination.resolve().is_relative_to(results_file.resolve())
        or (destination.exists() and destination.samefile(results_file))
    ):
        error(
            "USAGE_ERROR",
            "Choose a CSV separate from the input Results.",
            exit_code=EXIT_USAGE,
        )
    if not id_heading.strip() or id_heading.casefold() in {"turn", "quote"}:
        error(
            "USAGE_ERROR",
            "Use a nonblank identifier heading distinct from Turn and Quote.",
            exit_code=EXIT_USAGE,
        )
    try:
        results = load_results_object(str(results_file), sync_coop=False)
        names = [
            q.question_name
            for q in getattr(results.survey, "questions", ())
            if q.question_type == "interview"
        ]
        if question not in names:
            raise ValueError(
                f"{question!r} is not a saved interview question. Available interview questions: {names}."
            )
        namespace, sep, key = id_column.partition(".")
        if not sep or not key or (results and id_column not in results.columns):
            raise ValueError(
                f"Unknown identifier column {id_column!r}. Use ep results columns to find a qualified field."
            )
        participants, contributors = set(), set()
        count = 0
        with private_output(destination) as temp, temp.open(
            "w", encoding="utf-8", newline=""
        ) as stream:
            writer = csv.writer(stream)
            writer.writerow([id_heading, "Turn", "Quote"])
            for row_number, row in enumerate(results, 1):
                value = row.sub_dicts.get(namespace, {}).get(key)
                if type(value) not in (str, int, float) or not str(value).strip():
                    raise ValueError(
                        f"Results row {row_number} lacks a usable identifier in {id_column}."
                    )
                # Count the exact identifier written to CSV.
                value = str(value)
                participants.add(value)
                try:
                    for number, text in _turns(row.answer.get(question), role):
                        writer.writerow([value, number, text])
                        contributors.add(value)
                        count += 1
                except ValueError as exc:
                    raise ValueError(
                        f"Results row {row_number}, question {question}: {exc}"
                    ) from exc
    except Exception as exc:
        error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
    output(
        {
            "question": question,
            "role": role,
            "turn_count": count,
            "contributing_participants": len(contributors),
            "total_participants": len(participants),
            "result_rows": len(results),
            "saved": {
                "path": str(destination),
                "columns": [id_heading, "Turn", "Quote"],
            },
        }
    )
