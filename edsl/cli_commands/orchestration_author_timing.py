"""Native clock configuration and explicit time advances in local rehearsals."""

import json
import math
from types import SimpleNamespace
import click
from edsl import Survey
from edsl.workflows.deadlines import release_config, deadline_config
from edsl.workflows.live import validate_answers
from edsl.workflows.structured import validate_text_requirements
from .orchestration_author import (
    edit,
    named,
    ancestors,
    rehearsal_case,
    assigned_participants,
)


def register_timing_commands(author):
    @author.command("timing")
    @click.option("--step", required=True)
    @click.option(
        "--anchor-step",
        help="Ancestor settlement anchors both offsets; omitted deadline is relative to item opening.",
    )
    @click.option(
        "--release-after",
        type=float,
        help="Earliest release, in seconds after the anchor (including zero).",
    )
    @click.option(
        "--deadline-after",
        type=float,
        help="Expiry offset, in seconds after the anchor or item opening.",
    )
    @click.option("--on-expiry", type=click.Choice(["skip", "answer"]), default=None)
    @click.option(
        "--answer-json",
        multiple=True,
        help="QUESTION=JSON automatic expiry answer; repeat for every question.",
    )
    @edit
    def timing(
        data, step, anchor_step, release_after, deadline_after, on_expiry, answer_json
    ):
        """Declare native release/deadline offsets and an explicit expiry action."""
        row = named(data["steps"], step)
        if release_after is None and deadline_after is None:
            raise ValueError("Supply --release-after, --deadline-after, or both")
        if anchor_step is not None and anchor_step not in ancestors(data, row):
            raise ValueError("The anchor must be an ancestor of the timed step")
        if release_after is not None and anchor_step is None:
            raise ValueError("A scheduled release requires --anchor-step")
        if deadline_after is None and (on_expiry is not None or answer_json):
            raise ValueError("Expiry flags require --deadline-after")
        metadata = row["metadata"]
        if any(k in metadata for k in ["not_before", "deadline"]):
            raise ValueError(
                "Timing is already declared; rebuild with the intended configuration"
            )
        if release_after is not None:
            metadata["not_before"] = {
                "version": 1,
                "anchor_step": anchor_step,
                "seconds": release_after,
            }
        if deadline_after is not None:
            action = on_expiry or "skip"
            config = {"version": 1, "seconds": deadline_after, "on_expiry": action}
            if anchor_step is not None:
                config["anchor_step"] = anchor_step
            if answer_json:
                if action != "answer":
                    raise ValueError("Use --on-expiry answer with automatic answers")
                answers = {}
                for binding in answer_json:
                    key, separator, raw = binding.partition("=")
                    if not separator or not key or key in answers:
                        raise ValueError("Use unique QUESTION=JSON expiry answers")
                    answers[key] = json.loads(raw)
                survey = Survey.from_dict(row["survey"])
                if set(answers) != set(survey.question_names):
                    raise ValueError(
                        "Expiry answers must cover exactly the step's questions"
                    )
                answers = validate_answers(survey, answers)
                validate_text_requirements(
                    survey, answers, metadata.get("optional_text_questions", [])
                )
                config["answers"] = answers
            metadata["deadline"] = config
        stub = SimpleNamespace(
            metadata=metadata,
            answer_bounds=row.get("bounds", {}),
            survey=Survey.from_dict(row["survey"]),
        )
        release = release_config(stub)
        deadline = deadline_config(stub)
        if (
            release
            and deadline
            and deadline.get("anchor_step") == release["anchor_step"]
            and deadline["seconds"] <= release["seconds"]
        ):
            raise ValueError("The deadline must follow the scheduled release")

    @author.command("case-advance")
    @click.option("--case", required=True)
    @click.option(
        "--seconds",
        required=True,
        type=float,
        help="Advance a simulated clock after earlier case answers, without sleeping.",
    )
    @edit
    def advance(data, case, seconds):
        """Append a simulated-time advance after earlier case answers."""
        if not math.isfinite(seconds) or not 0 < seconds <= 86400:
            raise ValueError("Advance seconds must be finite and in (0, 86400]")
        rehearsal_case(data, case)["responses"].append({"advance_seconds": seconds})

    @author.command("completion")
    @click.option("--step", required=True)
    @click.option(
        "--kind",
        required=True,
        type=click.Choice(["all-assigned", "first-match", "quorum"]),
    )
    @click.option("--question")
    @click.option("--equals", help="JSON value that completes a first-match step.")
    @click.option("--count", type=click.IntRange(min=1))
    @edit
    def completion(data, step, kind, question, equals, count):
        """Set all-assigned, first-matching-answer or quorum completion."""
        from edsl.workflows.definition import AllAssigned, FirstMatchingAnswer, Quorum

        row = named(data["steps"], step)
        if "completion" in row:
            raise ValueError("Completion is already declared")
        if kind == "first-match":
            if question is None or equals is None or count is not None:
                raise ValueError(
                    "First-match requires --question and --equals, without --count"
                )
            survey = Survey.from_dict(row["survey"])
            questions = [q for q in survey.questions if q.question_name == question]
            if len(questions) != 1:
                raise ValueError("Choose a known question")
            value = validate_answers(Survey(questions), {question: json.loads(equals)})[
                question
            ]
            policy = FirstMatchingAnswer(question, value)
        elif kind == "quorum":
            if count is None or question is not None or equals is not None:
                raise ValueError(
                    "Quorum requires --count, without matching-answer flags"
                )
            if count > len(assigned_participants(data, row["assignee"])):
                raise ValueError("Quorum exceeds assigned participants")
            policy = Quorum(count)
        else:
            if question is not None or equals is not None or count is not None:
                raise ValueError(
                    "All-assigned does not take matching-answer or count flags"
                )
            policy = AllAssigned()
        row["completion"] = policy.to_dict()
