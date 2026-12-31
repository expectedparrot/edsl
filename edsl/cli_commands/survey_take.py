"""Record directly supplied responses to a local questionnaire."""

import json
from pathlib import Path
from uuid import uuid4

import click

from edsl.cli_shared import (
    EXIT_VALIDATION,
    EXIT_USAGE,
    error,
    private_output,
    output,
    raw_output_written,
    read_json_file,
    save_new_edsl_object,
)


def _question(interview, q):
    """Show the participant instructions and the raw JSON value expected by take."""
    from edsl.prompts import Prompt

    name = q.question_name
    context = interview.replacements()
    survey = interview.survey
    instructions = [
        Prompt(i.text).render(context).text
        for i in survey._relevant_instructions(survey.get(name))
    ]
    # The direct-response API takes an answer only, never a second line of commentary.
    prompt = (
        q.get_instructions()
        .render({**context, **q.data, "include_comment": False})
        .text
    )
    instructions.append(
        "\n".join(line.strip() for line in prompt.splitlines() if line.strip())
    )
    result = {
        "name": name,
        "question_text": q.question_text,
        "question_type": q.question_type,
        "question_options": getattr(q, "question_options", None),
        "instructions": "\n\n".join(instructions),
        "response_instructions": f'Submit a JSON object with key "{name}" and the raw answer as its value using --answers FILE or --answers -.',
    }
    if hasattr(q, "question_items"):
        result["question_items"] = q.question_items
    if interview.contextual and (
        interview.agent.visible_traits
        or interview.agent.instruction != interview.agent.default_instruction
    ):
        agent = interview.agent
        result["respondent_instructions"] = "\n".join(
            filter(None, [agent.instruction, agent.prompt().text])
        )
    # Some restrictions only run in EDSL validators and are absent from JSON Schema.
    limits = {
        k: v
        for k, v in q.data.items()
        if k
        in {
            "min_value",
            "max_value",
            "min_selections",
            "max_selections",
            "num_selections",
            "budget_sum",
            "min_list_items",
            "max_list_items",
            "permissive",
        }
        and v is not None
    }
    if limits:
        result["constraints"] = limits
    schema = q.response_model.model_json_schema(mode="validation")
    if "answer" in schema.get("properties", {}):
        result["answer_schema"] = {**schema["properties"]["answer"]}
        if "$defs" in schema:
            result["answer_schema"]["$defs"] = schema["$defs"]
    return result


def _reject(interview, q, exc):
    from pydantic import ValidationError

    if isinstance(exc, ValidationError):
        reasons = [
            {"path": e["loc"], "type": e["type"], "message": e["msg"]}
            for e in exc.errors(
                include_input=False, include_url=False, include_context=False
            )
        ]
    else:
        reasons = [{"message": str(getattr(exc, "message", exc))}]
    error(
        "VALIDATION_ERROR",
        f"Invalid answer for {q.question_name!r}. " + reasons[0]["message"],
        suggestion="Correct the answer and resubmit the update. No answers from this update were saved.",
        details=[
            {
                **interview.summary(),
                "question": q.question_name,
                "errors": reasons,
                "expected": _question(interview, q),
            }
        ],
        exit_code=EXIT_VALIDATION,
    )


def _validate(interview, answers, partial, drafting):
    from edsl.questions.exceptions import QuestionErrors
    from .survey_paths import _question_sequence, _routing_inputs, require_fixed_routing

    survey = interview.survey
    if not isinstance(answers, dict):
        raise ValueError("Provide a nonempty JSON object keyed by question name.")
    unknown = answers.keys() - set(survey.question_names)
    if unknown:
        raise ValueError(f"Unknown questions: {sorted(unknown)}.")
    require_fixed_routing(survey, with_context=interview.contextual)
    order = survey.question_order
    if (
        survey.question_sampling
        or survey.questions_to_randomize
        or survey.scale_direction_randomization
        or order.get("block_order")
        or any(block["method"] == "permute" for block in order["blocks"])
    ):
        raise ValueError(
            "Use a fixed survey order and fixed options for direct responses."
        )

    questions = survey.question_names_to_questions()
    decoded = {}
    entries = {}
    routing = _routing_inputs(survey)
    rendered = {}
    for name in _question_sequence(survey, decoded, interview.route_context(), routing):
        if name in entries:
            raise ValueError(f"Repeated question on the route: {name}.")
        if getattr(questions[name], "option_sample_size", None):
            raise ValueError(f"Question {name!r} requires sampled options.")
        q = rendered[name] = interview.render(questions[name])
        entry = {
            "question_presented": True,
            "question_options": getattr(q, "question_options", None),
        }
        entries[name] = entry
        if name not in answers:
            if drafting and name in routing:
                break
            if not partial and not drafting:
                raise ValueError(
                    f"Missing answer for {name!r}. Use --partial for an incomplete response."
                )
            continue
        try:
            validated = q.response_model.model_validate({"answer": answers[name]})
            raw = validated.model_dump(mode="json")["answer"]
            decoded[name] = q._translate_answer_code_to_answer(
                raw, interview.replacements()
            )
        except (ValueError, TypeError, QuestionErrors) as exc:
            _reject(interview, q, exc)
        entry["answer"] = decoded[name]
    if entries and not answers and not drafting:
        raise ValueError("Provide answers for this interview.")
    skipped = answers.keys() - entries.keys()
    if skipped:
        raise ValueError(f"Answers supplied for skipped questions: {sorted(skipped)}.")
    return entries, rendered


def _response(interview, entries, rendered, respondent):
    from edsl import Agent, Model
    from edsl.results import Result

    survey = interview.survey
    attributes = survey.question_to_attributes()
    for name, attrs in attributes.items():
        if name in rendered:
            attrs["question_text"] = rendered[name].question_text
            if hasattr(rendered[name], "question_items"):
                attrs["question_items"] = rendered[name].question_items
        attrs["question_options"] = entries.get(name, {}).get("question_options")
    response_id = str(uuid4())
    agent = (
        interview.agent.duplicate()
        if interview.contextual
        else Agent(name=response_id, instruction="")
    )
    labels = {"collection_interface": "cli", "respondent_kind": respondent}
    if labels.keys() & agent.traits.keys():
        raise ValueError(
            "Reserve collection_interface and respondent_kind for the direct response."
        )
    agent.traits = {**agent.traits, **labels}
    events = {
        name: {
            "presented": name in entries,
            "answered": "answer" in entries.get(name, {}),
            "started_at": None,
            "answered_at": None,
        }
        for name in survey.question_names
    }
    return Result(
        agent=agent,
        scenario=interview.scenario,
        model=Model("test"),
        iteration=interview.iteration,
        answer={
            name: entries.get(name, {}).get("answer") for name in survey.question_names
        },
        question_to_attributes=attributes,
        survey=survey,
        # Results already exposes iteration as a built-in column.
        metadata={k: v for k, v in interview.summary().items() if k != "iteration"},
        indices=interview.indices or None,
        validated_dict={
            f"{k}_validated": True for k, v in entries.items() if "answer" in v
        },
        randomization={
            "schema_version": 1,
            "design_version": 1,
            "assignment_unit": "direct_response",
            "assignment_id": response_id,
            "exposure_order": list(entries),
            "exposure_order_basis": "survey_route",
            "presented_options": {
                k: v["question_options"]
                for k, v in entries.items()
                if v["question_options"] is not None
            },
            "not_presented_questions": [
                k for k in survey.question_names if k not in entries
            ],
            "exposure_order_ties": [],
            "exposure_events": events,
        },
    )


def _draft_format(size):
    return "edsl.survey-response.v1" if size == 1 else "edsl.survey-responses.v1"


def _resume(path, digest, respondent, size, *, importing=False):
    if not importing and not path.exists():
        return [{}], respondent or "unspecified"
    state = read_json_file(str(path))
    if (
        not isinstance(state, dict)
        or not isinstance(state.get("survey_digest"), str)
        or state.get("format") != _draft_format(size)
    ):
        raise ValueError(
            "Resume with the original survey, assignment and interview selection, or choose a new draft."
        )
    if not importing and state["survey_digest"] != digest:
        raise ValueError(
            "Resume with the original survey, assignment and interview selection. "
            "If a schema upgrade changed the survey digest, verify the assignment "
            "and use --import-draft OLD.json --draft NEW.json to revalidate answers."
        )
    rows = [state.get("answers")] if size == 1 else state.get("interviews")
    if (
        not isinstance(rows, list)
        or not 1 <= len(rows) <= size
        or not all(isinstance(row, dict) for row in rows)
    ):
        raise ValueError("Invalid interview answers in draft.")
    kind = state.get("respondent")
    if kind not in ("human", "coding-agent", "unspecified") or (
        respondent and kind != respondent
    ):
        raise ValueError("Resume with the same respondent kind.")
    return rows, kind


def _advance(
    path, digest, rows, respondent, interviews, size, patch, clear, *, importing=False
):
    # Only the last row can be in progress. Never carry an answer across interviews.
    from itertools import islice

    if not isinstance(patch, dict):
        raise ValueError("Supply one JSON object for the current interview.")
    data = rows[-1]
    for name in clear:
        if name not in data:
            raise ValueError(f"No draft answer for {name!r}.")
        del data[name]
    data.update(patch)
    updated_index = len(rows) - 1
    if importing:
        # An old reader could drop enum and nested constraints. Recheck every
        # completed row under its own assignment before writing anything.
        for previous, interview in zip(rows[:-1], interviews):
            _validate(interview, previous, partial=False, drafting=False)
    else:
        interviews = islice(interviews, updated_index, None)
    for interview in interviews:
        entries, rendered = _validate(interview, data, partial=False, drafting=True)
        remaining = [name for name in entries if name not in data]
        if remaining or len(rows) == size:
            break
        data = {}
        rows.append(data)
    else:
        raise ValueError(
            "The assignment schedule ended before the requested interview."
        )

    question = _question(interview, rendered[remaining[0]]) if remaining else None
    state = {
        "format": _draft_format(size),
        "survey_digest": digest,
        "respondent": respondent,
    }
    progress = {}
    if size == 1:
        state["answers"] = data
    else:
        state["interviews"] = rows
        progress["completed_interviews"] = len(rows) - int(bool(remaining))
        if patch or clear:
            progress["updated_interview_index"] = updated_index
    with private_output(path) as tmp:
        tmp.write_text(
            json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    output(
        {
            "draft": str(path),
            "respondent": respondent,
            **interview.summary(),
            **progress,
            "validated": list(patch),
            "answered": list(data),
            "remaining": remaining,
            "next": question,
        }
    )


def _export(interviews, size, rows, respondent, partial):
    from edsl import Results

    if (
        not isinstance(rows, list)
        or len(rows) > size
        or not all(isinstance(row, dict) for row in rows)
    ):
        raise ValueError(
            f"Supply a JSON array of {size} answer objects in assignment order."
        )
    if size > 1 and partial and rows and not rows[-1]:
        # Advancing to a new interview creates an empty current row.
        rows = rows[:-1]
    if not rows:
        raise ValueError("No answered interviews to export.")
    if not partial and len(rows) != size:
        raise ValueError(
            f"Expected answers for all {size} interviews. Finish the draft or use --partial."
        )
    results = []
    for data, interview in zip(rows, interviews):
        try:
            entries, rendered = _validate(interview, data, partial, False)
        except ValueError as exc:
            if size == 1:
                raise
            raise ValueError(f"Interview {interview.index}: {exc}") from exc
        results.append(_response(interview, entries, rendered, respondent))
    if len(results) != len(rows):
        raise ValueError(
            "The assignment schedule ended before all answers were consumed."
        )
    summary = interview.summary() if size == 1 else {"planned_interviews": size}
    summary.update(
        rows=len(rows),
        answered=sum(map(len, rows)),
        validated=list(rows[0]) if size == 1 else [list(data) for data in rows],
    )
    return Results(survey=interview.survey, data=results), summary


@click.command("take")
@click.argument("survey_path", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--answers",
    help="JSON answers by question name for the current interview. For direct multi-row export, use an ordered array of objects. Use - for stdin.",
)
@click.option(
    "--respondent",
    type=click.Choice(["coding-agent", "human", "unspecified"]),
    help="Label the source of these answers. Preserved when resuming.",
)
@click.option(
    "--partial",
    is_flag=True,
    help="Allow missing answers except those needed for routing.",
)
@click.option("-o", "--output", "destination", help="New Results .ep or JSON file.")
@click.option(
    "--draft",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Start or resume a private JSON draft. Without -o, report the next question.",
)
@click.option(
    "--import-draft",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Revalidate an older draft into a new --draft file. Verify the same survey and assignment order first. This explicitly allows a changed survey digest.",
)
@click.option(
    "--clear",
    multiple=True,
    help="Remove a draft answer by name before applying new answers.",
)
@click.option(
    "--agents",
    "--personas",
    type=click.Path(exists=True, dir_okay=False),
    help="Local AgentList for a Survey.",
)
@click.option(
    "--scenarios",
    type=click.Path(exists=True, dir_okay=False),
    help="Local ScenarioList for a Survey.",
)
@click.option(
    "--interview-index",
    type=click.IntRange(min=0),
    default=None,
    help="Select a single zero-based interview. By default take all interviews in assignment order.",
)
def take(
    survey_path,
    answers,
    respondent,
    partial,
    destination,
    draft,
    import_draft,
    clear,
    agents,
    scenarios,
    interview_index,
):
    """Take a local Survey or Jobs schedule and save one Results file.

    No inference or network access. Inspect data.next for the rendered prompt,
    instructions and raw answer schema. Lists are crossed by default. Use
    ep jobs take with a saved Jobs file for specific assignments.
    Use fixed wording, menus and order. Branches follow the supplied answers.

    Save one or more answers at a time with --draft. Later values replace
    earlier ones by name in the current interview. Completing a row advances
    to the next interview. Resume with the same inputs and draft. When
    data.next is null, finalize the draft with -o for all rows.

    \b
    ep surveys take survey.ep --draft work.json --respondent coding-agent
    ep surveys take survey.ep --draft work.json --answers answers.json
    ep surveys take survey.ep --draft work.json -o response.ep
    ep surveys take survey.ep --agents people.ep --scenarios places.ep --interview-index 1 --draft one.json
    ep jobs take paired.ep --draft pairs.json
    ep jobs take paired.ep --draft pairs.json -o pairs.ep
    """
    from edsl.base import BaseException as EdslError
    from .take_interview import interview_schedule

    if import_draft and (
        not draft or draft.exists() or destination or answers or clear or partial
    ):
        error(
            "USAGE_ERROR",
            "Use --import-draft with a new --draft path and no answer edits or export.",
            exit_code=EXIT_USAGE,
        )
    if not draft and (not answers or not destination or clear):
        error(
            "USAGE_ERROR",
            "Supply --answers and --output or use --draft.",
            exit_code=EXIT_USAGE,
        )
    if draft and destination and (answers or clear):
        error(
            "USAGE_ERROR",
            "Save your draft changes first, then use -o separately.",
            exit_code=EXIT_USAGE,
        )
    if draft and (draft.suffix != ".json" or draft.is_symlink()):
        error(
            "USAGE_ERROR",
            "Choose a local .json file for --draft.",
            exit_code=EXIT_USAGE,
        )
    try:
        interviews, size, digest = interview_schedule(
            survey_path, agents, scenarios, interview_index
        )
        if draft:
            rows, respondent = _resume(
                import_draft or draft,
                digest,
                respondent,
                size,
                importing=bool(import_draft),
            )
            if not destination:
                patch = read_json_file(answers) if answers else {}
                return _advance(
                    draft,
                    digest,
                    rows,
                    respondent,
                    interviews,
                    size,
                    patch,
                    clear,
                    importing=bool(import_draft),
                )
        else:
            supplied = read_json_file(answers)
            rows = [supplied] if size == 1 else supplied
            respondent = respondent or "unspecified"
        results, summary = _export(interviews, size, rows, respondent, partial)
    except (ValueError, EdslError) as exc:
        error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
    saved = save_new_edsl_object(results, destination)
    if not raw_output_written(saved):
        output(
            {
                "object_type": "Results",
                **summary,
                "respondent": respondent,
                "saved": saved,
            }
        )
