"""Local questionnaire screens and scenario export for cognitive probes."""

import json
import re
from collections import Counter

import click

from edsl.cli_shared import (
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    load_json_object,
    output,
    save_new_edsl_object,
)


def _screen(question, wpm, text_seconds):
    text = question.question_text
    words = re.findall(r"[\w'-]+", text.casefold())
    options = getattr(question, "question_options", None)
    labels = getattr(question, "option_labels", None)
    flags = []
    if not text.strip():
        flags.append("empty_prompt")
    if len(words) > 30:
        flags.append("long_prompt")
    if "and" in words and "?" in text:
        flags.append("possible_double_barrel")
    if re.search(r"\bnot\b.*\b(not|never|except)\b", text, re.I):
        flags.append("possible_double_negative")
    if set(words) & {
        "often",
        "sometimes",
        "recently",
        "usually",
        "regularly",
        "frequently",
        "rarely",
        "generally",
    }:
        flags.append("vague_reference")
    if set(words) & {"construct", "utilize", "operationalize", "paradigm", "synergy"}:
        flags.append("possible_jargon")
    if "{{" in text or isinstance(options, str):
        flags.append("check_rendered_wording")
    choices = options if isinstance(options, (list, tuple)) else []
    normalized = Counter(" ".join(str(x).casefold().split()) for x in choices)
    if any(count > 1 for count in normalized.values()):
        flags.append("duplicate_options")
    if any(a and a != b and a in b for a in normalized for b in normalized):
        flags.append("check_option_overlap")
    # Estimate work on the written form only. Dynamic content needs a separate rehearsal.
    seconds = (
        60 * len(words) / wpm
        + 3.5
        + 0.6 * len(choices)
        + (
            3
            if re.search(r"\b(past|last|remember|recall|how many)\b", text, re.I)
            else 1
        )
        + (
            text_seconds
            if question.question_type in ("free_text", "list", "interview")
            else 1
        )
    )
    return {
        "question": question.question_name,
        "word_count": len(words),
        "option_count": len(choices),
        "flags": flags,
        "estimated_seconds": round(seconds, 2),
    }, {
        "wording": text,
        "type": question.question_type,
        "options": options,
        "labels": labels,
    }


@click.command()
@click.argument("survey_path", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--routes",
    help="Named sample answers as JSON or a file, as in check-paths --routes.",
)
@click.option(
    "--question",
    multiple=True,
    help="Restrict the exported probes to these names. Repeatable.",
)
@click.option(
    "--probe-items",
    type=click.Path(dir_okay=False),
    help="Save a new ScenarioList for item-by-item cognitive probes.",
)
@click.option(
    "--words-per-minute", default=200, show_default=True, type=click.IntRange(min=1)
)
@click.option(
    "--text-seconds", default=20, show_default=True, type=click.IntRange(min=0)
)
def pretest(survey_path, routes, question, probe_items, words_per_minute, text_seconds):
    """Screen wording and estimate burden offline. No model calls.

    ep surveys pretest survey.ep --routes routes.json --probe-items items.ep
    """
    from edsl import Scenario, ScenarioList
    from edsl.surveys.questionnaire_review import source_digest
    from .survey_paths import question_routes
    from .surveys import _load_survey

    survey = _load_survey(survey_path, preview=True)
    if question and not probe_items:
        error("USAGE_ERROR", "--question requires --probe-items.", exit_code=EXIT_USAGE)
    if probe_items == "-":
        error(
            "USAGE_ERROR", "Choose a new file for --probe-items.", exit_code=EXIT_USAGE
        )
    try:
        if not survey.questions or set(question) - set(survey.question_names):
            raise ValueError("Select existing questions in a nonempty survey.")
        digest = source_digest(survey)
        items = {}
        scenarios = []
        for q in survey.questions:
            item, prompt = _screen(q, words_per_minute, text_seconds)
            items[q.question_name] = item
            if probe_items and (not question or q.question_name in question):
                scenarios.append(
                    Scenario(
                        {
                            "item_id": q.question_name,
                            "instrument_digest": digest,
                            "item_json": json.dumps(prompt, ensure_ascii=False),
                        }
                    )
                )
        paths = (
            question_routes(survey, load_json_object(routes))
            if routes is not None
            else {}
        )
        report = {
            "source_digest": digest,
            "items": list(items.values()),
            "assumptions": {
                "words_per_minute": words_per_minute,
                "text_seconds": text_seconds,
                "basis": "Heuristic for written items only. Routes cover supplied cases. Times are estimates.",
            },
            "all_items_seconds": round(
                sum(i["estimated_seconds"] for i in items.values()), 2
            ),
            "routes": {
                label: {
                    "questions": path,
                    "estimated_seconds": round(
                        sum(items[q]["estimated_seconds"] for q in path), 2
                    ),
                }
                for label, path in paths.items()
            },
        }
        if paths:
            report["untested_questions"] = sorted(
                set(items).difference(*paths.values())
            )
        if probe_items:
            report["probe_count"] = len(scenarios)
            report["saved"] = save_new_edsl_object(ScenarioList(scenarios), probe_items)
        output(report)
    except (ValueError, TypeError, KeyError, OSError) as exc:
        error("PRETEST_ERROR", str(exc), exit_code=EXIT_VALIDATION)
