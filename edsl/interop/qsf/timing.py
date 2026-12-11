"""Bind a Qualtrics Timing item to the Humanize page that will actually be served."""

from collections import Counter
import re

from ...coop.coop_humanize_schema import (
    _is_background_question,
    validate_humanize_schema,
)
from ...coop.exceptions import HumanizeSchemaValidationError
from .questions import source_number
from .skips import skip_statements


METRICS = {
    "First Click": "first_click",
    "Last Click": "last_click",
    "Page Submit": "page_submit",
    "Click Count": "click_count",
    "#QuestionText, TimingPageSubmit#": "page_submit",
    "#QuestionText, TimingClickCount#": "click_count",
}


def seconds(value):
    value = source_number(value)
    if value < 0:
        raise ValueError("Negative timing duration")
    return value


def controls(raw, element):
    config = raw.get("Configuration") or {}
    if raw.get("Selector") != "PageTimer" or not isinstance(config, dict):
        raise ValueError("Unrecognized timing selector or configuration")
    unknown = config.keys() - {
        "QuestionDescriptionOption",
        "MinSeconds",
        "MaxSeconds",
        "ShowTimer",
    }
    if unknown:
        raise ValueError("Review source timing settings: " + ", ".join(sorted(unknown)))
    visibility = raw.get("DataVisibility") or {}
    if (
        any(
            raw.get(k)
            for k in (
                "QuestionJS",
                "DisplayLogic",
                "InPageDisplayLogic",
                "Randomization",
                "SkipLogic",
                "Language",
            )
        )
        or raw.get("Validation") not in (None, {}, "None")
        or raw.get("PrivateData")
        or not isinstance(visibility, dict)
        or any(visibility.values())
    ):
        raise ValueError(
            "Timer has custom behavior, translations, validation or visibility"
        )
    ids = {}
    choices = raw.get("Choices")
    if not isinstance(choices, dict) or not choices:
        raise ValueError("Timer has no named metrics")
    for choice_id, choice in choices.items():
        metric = (
            METRICS.get(choice.get("Display")) if isinstance(choice, dict) else None
        )
        if not metric or metric in ids:
            raise ValueError("Unrecognized or duplicate timing metric")
        ids[metric] = str(choice_id)
    minimum = seconds(config.get("MinSeconds", 0))
    maximum = seconds(config.get("MaxSeconds", 0))
    if maximum and maximum < minimum:
        raise ValueError("Automatic advance precedes the minimum viewing time")
    clock = str(config.get("ShowTimer", False)).lower()
    if clock not in {"0", "1", "true", "false"}:
        raise ValueError("Unrecognized timer visibility setting")
    tag = raw.get("DataExportTag")
    if not isinstance(tag, str) or not tag.strip():
        raise ValueError("Missing timing export tag")
    qid = element.question_id
    key = "qsf_" + qid
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", key):
        raise ValueError("Source QID cannot be used as a timer key")
    timer = dict(
        key=key,
        source=dict(qid=qid, export_tag=tag, choice_ids=ids),
        metrics=list(ids),
        min_seconds=minimum,
        auto_advance_seconds=maximum or None,
        show_timer=clock in {"1", "true"},
    )
    rules = skip_statements(element)
    if rules:
        rule = rules[0]
        locator = f"q://{qid}/ChoiceNumericEntryValue/{ids.get('page_submit')}"
        if (
            len(rules) != 1
            or not isinstance(rule, dict)
            or "page_submit" not in ids
            or rule.get("Condition") != "LessThan"
            or rule.get("SkipToDestination") != "ENDOFSURVEY"
            or (rule.get("ChoiceLocator") or rule.get("Locator")) != locator
            or rule.get("Locator", locator) != locator
            or rule.get("QuestionID", qid) != qid
        ):
            raise ValueError("Unsupported timing skip predicate or destination")
        timer["end_if_submit_before_seconds"] = seconds(rule.get("Value"))
    return timer


def bind_timers(survey, occurrences, raw_questions, survey_options):
    if not any(q.get("QuestionType") == "Timing" for q in raw_questions.values()):
        return []
    question_names = survey.question_names
    occupied = set(question_names)
    groups = {
        tuple(question_names[a : b + 1]): name
        for name, (a, b) in survey.question_groups.items()
    }
    records = []
    for block, flow_id, _, rows, eligibility in occurrences:
        pages = [[]]
        for element in block.elements:
            if element.kind == "page_break":
                pages.append([])
            else:
                pages[-1].append(element)
        options = block.raw.get("Options") or {}
        for page_number, page in enumerate(pages, 1):
            timed = [
                e
                for e in page
                if raw_questions.get(e.question_id, {}).get("QuestionType") == "Timing"
            ]
            if not timed:
                continue
            members = [e for e in page if e not in timed]
            native = tuple(
                item for e in members for item in rows.get(e.question_id, (None, []))[1]
            )
            names = tuple(item.question_name for item in native)
            for element in timed:
                qid = element.question_id
                raw = raw_questions[qid]
                record = dict(
                    qid=qid,
                    export_tag=raw.get("DataExportTag"),
                    flow_id=flow_id,
                    block_id=block.id,
                    source_page=page_number,
                )
                records.append(record)
                try:
                    timer = controls(raw, element)
                    if len(timed) != 1:
                        raise ValueError("Multiple timers share the source page")
                    if options.get("RandomizeQuestions") not in (
                        None,
                        False,
                        "false",
                        "None",
                    ):
                        raise ValueError(
                            "Randomized questions require a resolved page order"
                        )
                    if survey_options.get("QuestionsPerPage") not in (None, "", "0", 0):
                        raise ValueError(
                            "Survey-wide automatic pagination requires resolving page breaks"
                        )
                    if any(e.question_id in eligibility for e in page):
                        raise ValueError(
                            "Enclosing flow, loop or display conditions require resolution"
                        )
                    if any(
                        raw_questions.get(e.question_id, {}).get("DisplayLogic")
                        for e in members
                    ):
                        raise ValueError(
                            "Conditional members require resolving the displayed page"
                        )
                    if not members or any(
                        not rows.get(e.question_id, (None, []))[1] for e in members
                    ):
                        raise ValueError(
                            "Timed page is empty or contains an unmapped item"
                        )
                    if all(_is_background_question(item) for item in native) or any(
                        item.question_type == "interview" for item in native
                    ):
                        raise ValueError("Timer requires a visible non-interview page")
                    if names not in groups:
                        raise ValueError("Native group does not match the source page")
                    if any(
                        f"timing_{timer['key']}_{m}" in occupied
                        for m in [*timer["metrics"], "visit"]
                    ):
                        raise ValueError(
                            "Timing field collides with an existing survey item"
                        )
                    timer["page"] = {"group": groups[names]}
                    record["timer"] = timer
                except (ValueError, TypeError) as exc:
                    record["reason"] = str(exc)
    if not records:
        return records
    tags = Counter(r["export_tag"] for r in records if isinstance(r["export_tag"], str))
    keys = Counter(r["qid"] for r in records)
    layout_error = None
    if any("timer" in r for r in records):
        try:
            validate_humanize_schema(survey, {"survey": {"presentation": "group"}})
        except HumanizeSchemaValidationError as exc:
            layout_error = str(exc).splitlines()[0]
    for r in records:
        if "timer" in r and (
            layout_error or tags[r["export_tag"]] > 1 or keys[r["qid"]] > 1
        ):
            r.pop("timer")
            r["reason"] = (
                layout_error or "Timing QID or export tag is repeated across placements"
            )
    return records
