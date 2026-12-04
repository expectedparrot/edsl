"""Rehearse the pages of a grouped Humanize survey using supplied outcomes."""

import csv
from itertools import zip_longest
from pathlib import Path

from edsl.cli_shared import private_output
from edsl.coop.coop_humanize_schema import _is_background_question
from edsl.instructions import ChangeInstruction, Instruction


def _trace(survey, route, samples, routing_inputs):
    if not isinstance(samples, dict):
        raise ValueError(
            f"{route}: provide an object of question names and sample answers."
        )
    unknown = samples.keys() - set(survey.question_names)
    if unknown:
        raise ValueError(f"{route}: unknown answer keys: {', '.join(sorted(unknown))}.")
    context = {}
    group = None
    visited_groups = set()
    pages = []
    background = []
    while True:
        page = survey.next_group(group, context)
        if page["is_end"]:
            return {"name": route, "pages": pages, "background_questions": background}
        group = page["group_name"]
        if group in visited_groups:
            raise ValueError(f"{route}: navigation revisited group {group!r}.")
        visited_groups.add(group)
        items = []
        questions = []
        for item in page["items"]:
            name = item.name
            if isinstance(item, ChangeInstruction):
                continue
            if isinstance(item, Instruction):
                items.append(name)
                continue
            hidden = _is_background_question(item)
            if hidden:
                background.append(name)
            else:
                questions.append(name)
                items.append(name)
            if item.question_type == "survey_message":
                context[name] = "continued"
            elif name in samples:
                context[name] = samples[name]
            elif name in routing_inputs:
                kind = "background outcome" if hidden else "respondent answer"
                raise ValueError(
                    f"{route}: supply a sample {kind} for routing question {name!r}."
                )
        if questions:
            pages.append(
                {
                    "page": len(pages) + 1,
                    "group": group,
                    "items": items,
                    "question_names": questions,
                }
            )


def _expected_answers(route, steps, hidden_names):
    samples = {}
    if isinstance(steps, dict):
        samples = steps.get("background_answers", {})
        if not isinstance(samples, dict) or samples.keys() - hidden_names:
            raise ValueError(
                f"{route}: background_answers may contain only background question names."
            )
        samples = dict(samples)
        steps = steps.get("pages")
    if not isinstance(steps, list) or not steps:
        raise ValueError(f"Path {route!r} needs at least one expected page.")
    for i, step in enumerate(steps, 1):
        if not isinstance(step, dict) or not isinstance(step.get("page"), list):
            raise ValueError(
                f"{route}, page {i}: provide a page list of question names."
            )
        submitted = step.get("answers", {})
        if not isinstance(submitted, dict) or not set(submitted).issubset(step["page"]):
            raise ValueError(
                f"{route}, page {i}: answer keys must be questions on this page."
            )
        samples.update(submitted)
    return samples, steps


def grouped_page_report(survey, routes, *, expectations=False):
    if not routes:
        raise ValueError("Provide at least one named respondent route.")
    if survey.question_order.get("blocks") or survey.question_sampling:
        raise ValueError(
            "A fixed question order is required to rehearse grouped pages."
        )
    names = survey.question_names
    routing_inputs = {
        names[idx]
        for rule in survey.rule_collection
        for idx in rule.named_questions_by_index
    }
    hidden_names = {
        q.question_name for q in survey.questions if _is_background_question(q)
    }
    traces = []
    for name, spec in routes.items():
        samples, steps = (
            _expected_answers(name, spec, hidden_names)
            if expectations
            else (spec, None)
        )
        trace = _trace(survey, name, samples, routing_inputs)
        if expectations:
            expected = [step["page"] for step in steps]
            actual = [page["question_names"] for page in trace["pages"]]
            for i, (want, got) in enumerate(zip_longest(expected, actual), 1):
                if want != got:
                    raise ValueError(
                        f"{name}, page {i}: expected {want or 'end'}, got {got or 'end'}"
                    )
        traces.append(trace)
    return traces


def write_page_csv(path: Path, traces, inputs):
    for source in inputs:
        try:
            collides = path.resolve().is_relative_to(Path(source).resolve())
        except OSError:  # Inline JSON may be longer than a filesystem path.
            continue
        if collides:
            raise ValueError(
                "Choose a CSV destination separate from all rehearsal inputs."
            )
    with private_output(path) as temporary, temporary.open(
        "w", encoding="utf-8", newline=""
    ) as stream:
        writer = csv.writer(stream)
        writer.writerow(["route", "page", "items"])
        for trace in traces:
            for page in trace["pages"]:
                writer.writerow([trace["name"], page["page"], " ".join(page["items"])])
