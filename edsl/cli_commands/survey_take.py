"""Record one directly supplied response to a local questionnaire."""

import json
from pathlib import Path
from uuid import uuid4

import click

from edsl.cli_shared import (
    EXIT_VALIDATION,
    EXIT_USAGE,
    private_output,
    error,
    output,
    raw_output_written,
    read_json_file,
    save_new_edsl_object,
)


def _validate(survey, answers, partial, drafting):
    from edsl.questions.exceptions import QuestionAnswerValidationError
    from edsl.questions.question_base_gen_mixin import TemplateRenderer
    from .survey_answers import has_dynamic_options
    from .survey_paths import _question_sequence, _routing_inputs, require_fixed_routing

    if not isinstance(answers, dict) or (not drafting and not answers):
        raise ValueError("Provide a nonempty JSON object keyed by question name.")
    unknown = answers.keys() - set(survey.question_names)
    if unknown:
        raise ValueError(f"Unknown questions: {sorted(unknown)}.")
    require_fixed_routing(survey)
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
    for name in _question_sequence(survey, decoded, {}, routing):
        if name in entries:
            raise ValueError(f"Repeated question on the route: {name}.")
        q = questions[name]
        if (
            TemplateRenderer.has_jinja_syntax(q.question_text)
            or has_dynamic_options(q)
            or getattr(q, "option_sample_size", None)
        ):
            raise ValueError(f"Question {name!r} needs rendered wording or options.")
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
        except (ValueError, TypeError, QuestionAnswerValidationError) as exc:
            raise ValueError(
                f"Invalid answer for {name!r}. Check ep surveys response-schema."
            ) from exc
        entry["answer"] = decoded[name]
    skipped = answers.keys() - entries.keys()
    if skipped:
        raise ValueError(f"Answers supplied for skipped questions: {sorted(skipped)}.")
    return entries


def _response(survey, entries, respondent):
    from edsl import Results

    for name in survey.question_names:
        entries.setdefault(name, {"question_presented": False})

    # Preserve missing answers and the questionnaire. There was no model call
    # and we have no timing observations for this respondent.
    row = {
        "response_uuid": str(uuid4()),
        "response_json_string": json.dumps(entries, allow_nan=False),
        "agent_traits_json_string": json.dumps(
            {
                "collection_interface": "cli",
                "respondent_kind": respondent,
            }
        ),
        "randomization_json_string": json.dumps(
            {
                "assignment_unit": "direct_response",
                "exposure_order": [
                    k for k, v in entries.items() if v["question_presented"]
                ],
                "exposure_order_basis": "survey_route",
                "exposure_events": {
                    k: {
                        "presented": v["question_presented"],
                        "answered": "answer" in v,
                        "started_at": None,
                        "answered_at": None,
                    }
                    for k, v in entries.items()
                },
            }
        ),
    }
    return Results.from_human_responses(survey, [row], decode_files=False)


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
        raise ValueError("Use a new draft or resume the original survey revision.")
    kind = state.get("respondent")
    if kind not in ("human", "coding-agent", "unspecified") or (
        respondent and kind != respondent
    ):
        raise ValueError("Resume with the same respondent kind.")
    return state["answers"], kind


def _save_draft(path, digest, data, respondent, survey, entries):
    state = {
        "format": "edsl.survey-response.v1",
        "survey_digest": digest,
        "respondent": respondent,
        "answers": data,
    }
    with private_output(path) as tmp:
        tmp.write_text(
            json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    remaining = [name for name in entries if name not in data]
    question = None
    if remaining:
        name = remaining[0]
        question = {"name": name, **survey.question_to_attributes()[name]}
    output(
        {
            "draft": str(path),
            "respondent": respondent,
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
def take(survey_path, answers, respondent, partial, destination, draft, clear):
    """Take a local survey with supplied answers and save one row of Results.

    No inference or network access. Inspect the questionnaire with surveys show
    and use surveys response-schema for raw answer types and option codes.
    Use fixed wording, menus and order. Branches follow the supplied answers.

    Save one or more answers at a time with --draft. Later values replace
    earlier ones by name. Use -o to finalize the saved draft separately.

    \b
    ep surveys take survey.ep --draft work.json --respondent coding-agent
    ep surveys take survey.ep --draft work.json --answers answers.json
    ep surveys take survey.ep --draft work.json -o response.ep
    """
    from .surveys import _load_survey

    from edsl.surveys.questionnaire_review import source_digest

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
    survey = _load_survey(survey_path, preview=True)
    try:
        data = {}
        if draft:
            digest = source_digest(survey)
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
        entries = _validate(survey, data, partial, not destination)
        if not destination:
            return _save_draft(draft, digest, data, respondent, survey, entries)
        results = _response(survey, entries, respondent)
    except ValueError as exc:
        error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
    saved = save_new_edsl_object(results, destination)
    if not raw_output_written(saved):
        output(
            {
                "object_type": "Results",
                "rows": 1,
                "answered": len(data),
                "respondent": respondent,
                "saved": saved,
            }
        )
