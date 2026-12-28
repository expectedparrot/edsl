"""Record one directly supplied response to a local questionnaire."""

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
    if not isinstance(answers, dict) or (not drafting and not answers):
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
            decoded[name] = q._translate_answer_code_to_answer(raw)
        except (ValueError, TypeError, QuestionErrors) as exc:
            _reject(interview, q, exc)
        entry["answer"] = decoded[name]
    skipped = answers.keys() - entries.keys()
    if skipped:
        raise ValueError(f"Answers supplied for skipped questions: {sorted(skipped)}.")
    return entries, rendered


def _response(interview, entries, rendered, respondent):
    from edsl import Agent, Model, Results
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
    result = Result(
        agent=agent,
        scenario=interview.scenario,
        model=Model("test"),
        iteration=interview.iteration,
        answer={
            name: entries.get(name, {}).get("answer") for name in survey.question_names
        },
        question_to_attributes=attributes,
        survey=survey,
        metadata=interview.summary(),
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
    return Results(survey=survey, data=[result])


def _resume(path, digest, respondent):
    if not path.exists():
        return {}, respondent or "unspecified"
    state = read_json_file(str(path))
    if (
        not isinstance(state, dict)
        or state.get("survey_digest") != digest
        or state.get("format") != "edsl.survey-response.v1"
        or not isinstance(state.get("answers"), dict)
    ):
        raise ValueError(
            "Use a new draft or resume the original survey revision and interview context."
        )
    kind = state.get("respondent")
    if kind not in ("human", "coding-agent", "unspecified") or (
        respondent and kind != respondent
    ):
        raise ValueError("Resume with the same respondent kind.")
    return state["answers"], kind


def _save_draft(path, digest, data, respondent, interview, entries, rendered, updated):
    state = {
        "format": "edsl.survey-response.v1",
        "survey_digest": digest,
        "respondent": respondent,
        "answers": data,
    }
    remaining = [name for name in entries if name not in data]
    question = _question(interview, rendered[remaining[0]]) if remaining else None
    with private_output(path) as tmp:
        tmp.write_text(
            json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    output(
        {
            "draft": str(path),
            "respondent": respondent,
            **interview.summary(),
            "validated": list(updated),
            "answered": list(data),
            "remaining": remaining,
            "next": question,
        }
    )


@click.command("take")
@click.argument("survey_path", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--answers",
    help="JSON object of raw answers by question name. Use - for stdin.",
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
    default=0,
    show_default=True,
    help="Select one interview in EDSL assignment order. Use a separate draft per interview.",
)
def take(
    survey_path,
    answers,
    respondent,
    partial,
    destination,
    draft,
    clear,
    agents,
    scenarios,
    interview_index,
):
    """Answer one local Survey or Jobs interview and save one row of Results.

    No inference or network access. Inspect data.next for the rendered prompt,
    instructions and raw answer schema. Lists are crossed by default. Use
    ep jobs take with a saved Jobs file for specific assignments.
    Use fixed wording, menus and order. Branches follow the supplied answers.

    Save one or more answers at a time with --draft. Later values replace
    earlier ones by name. Use -o to finalize the saved draft separately.

    \b
    ep surveys take survey.ep --draft work.json --respondent coding-agent
    ep surveys take survey.ep --draft work.json --answers answers.json
    ep surveys take survey.ep --draft work.json -o response.ep
    ep surveys take survey.ep --agents people.ep --scenarios places.ep --interview-index 1 --draft one.json
    ep jobs take paired.ep --interview-index 1 --draft pair.json
    """
    from edsl.base import BaseException as EdslError
    from .take_interview import select_interview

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
        interview = select_interview(survey_path, agents, scenarios, interview_index)
        patch = {}
        data = {}
        if draft:
            digest = interview.digest()
            data, respondent = _resume(draft, digest, respondent)
            for name in clear:
                if name not in data:
                    raise ValueError(f"No draft answer for {name!r}.")
                del data[name]
        if answers:
            patch = read_json_file(answers)
            if not isinstance(patch, dict):
                raise ValueError("Expected a JSON object of answers.")
            data.update(patch)
        respondent = respondent or "unspecified"
        entries, rendered = _validate(interview, data, partial, not destination)
        if not destination:
            return _save_draft(
                draft, digest, data, respondent, interview, entries, rendered, patch
            )
        results = _response(interview, entries, rendered, respondent)
    except (ValueError, EdslError) as exc:
        error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
    saved = save_new_edsl_object(results, destination)
    if not raw_output_written(saved):
        output(
            {
                "object_type": "Results",
                **interview.summary(),
                "validated": list(data),
                "rows": 1,
                "answered": len(data),
                "respondent": respondent,
                "saved": saved,
            }
        )
