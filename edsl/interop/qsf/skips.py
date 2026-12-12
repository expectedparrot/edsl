"""Translate post-answer rules attached to a QSF block element."""

import re
from collections import defaultdict

from ...surveys.base import EndOfSurvey


def skip_statements(element):
    raw = element.raw.get("SkipLogic") or []
    if isinstance(raw, dict):
        return [raw] if "Condition" in raw else list(raw.values())
    return raw if isinstance(raw, list) else [raw]


def source_page_elements(block, raw_questions):
    """Yield each element with its Qualtrics page number, including implicit skip breaks."""
    page = 1
    after_skip = False
    options = block.raw.get("Options") or {}
    default_order = options.get("RandomizeQuestions") in (None, False, "false", "None")
    for element in block.elements:
        if element.kind == "page_break":
            page += 1
            after_skip = False
            continue
        if after_skip:
            page += 1
        yield page, element
        # Timing cutoffs act on page submission. Only a respondent question
        # with post-answer skip logic introduces this implicit page break.
        raw = raw_questions.get(element.question_id, {})
        after_skip = bool(
            default_order
            and element.kind == "question"
            and raw.get("QuestionType") not in (None, "Timing")
            and skip_statements(element)
        )


def predicate(rule, question, items, *, allow_missing=False):
    """Return a native rule expression and its triggering choice, if applicable."""
    locator = rule.get("ChoiceLocator") or rule.get("Locator") or ""
    condition = rule.get("Condition")
    if (
        condition == "Displayed"
        and locator == f"q://{question.id}/DisplayableQuestion/1"
    ):
        return "True", None
    if len(items) != 1 or items[0].question_type not in (
        "multiple_choice",
        "checkbox",
        "linear_scale",
    ):
        raise ValueError("predicate requires source answer or presentation state")
    match = re.fullmatch(r"q://([^/]+)/SelectableChoice/([^/]+)", locator)
    if (
        not match
        or match[1] != question.id
        or condition not in ("Selected", "NotSelected")
    ):
        raise ValueError("unsupported predicate or locator")
    choices = {
        c.id: label
        for c, label in zip(question.choices, items[0].question_options, strict=True)
    }
    if match[2] not in choices:
        raise ValueError("choice ID missing from source question")
    label = choices[match[2]]
    # The source label is data inside a Python literal in a Jinja rule.
    # Escape braces to keep source text literal during the template pass.
    literal = repr(label).replace("{", r"\x7b").replace("}", r"\x7d")
    name = items[0].question_name
    reference = name + ".answer"
    if allow_missing:
        # A navigator can test a page in an unvisited branch. Supply a valid
        # Python literal during Jinja rendering so the enclosing guard can skip it.
        reference += f" if {name} else 'None'"
    answer = "{{ " + reference + " }}"
    if items[0].question_type == "checkbox":
        op = "in" if condition == "Selected" else "not in"
        return f"{literal} {op} ({answer} or [])", label
    op = "==" if condition == "Selected" else "!="
    return f"{answer} {op} {literal}", label


def install_block_skips(
    survey, block, rows_by_qid, end_index, repeated, eligibility_notes, audit
):
    """Install unambiguous jumps. Keep the entire source decision for review on ambiguity."""
    names = survey.question_names
    for element in block.elements:
        rules = skip_statements(element)
        if not rules:
            continue
        owner = element.question_id
        question, items = rows_by_qid.get(owner, (None, []))
        compiled = []
        try:
            if not items or owner in repeated:
                raise ValueError("source item omitted or repeated in flow")
            if owner in eligibility_notes:
                raise ValueError(eligibility_notes[owner])
            for rule in rules:
                if not isinstance(rule, dict):
                    raise ValueError("unrecognized skip statement")
                expression, choice = predicate(rule, question, items)
                target = rule.get("SkipToDestination")
                if target == "ENDOFSURVEY":
                    destination = EndOfSurvey
                elif target == "ENDOFBLOCK":
                    destination = (
                        names[end_index] if end_index < len(names) else EndOfSurvey
                    )
                elif (
                    target in rows_by_qid
                    and target not in repeated
                    and target not in eligibility_notes
                    and rows_by_qid[target][1]
                ):
                    destination = rows_by_qid[target][1][0].question_name
                else:
                    raise ValueError("target omitted, repeated or outside source block")
                if destination is not EndOfSurvey and names.index(
                    destination
                ) <= names.index(items[-1].question_name):
                    raise ValueError("target is not a forward destination")
                compiled.append((expression, choice, destination))
            # A single-choice selection can only satisfy one distinct Selected choice.
            exclusive = (
                len(items) == 1
                and items[0].question_type in ("multiple_choice", "linear_scale")
                and all(r.get("Condition") == "Selected" for r in rules)
                and len({c for _, c, _ in compiled}) == len(compiled)
            )
            if len({dest for _, _, dest in compiled}) > 1 and not exclusive:
                raise ValueError(
                    "overlapping predicates may have different destinations"
                )
        except ValueError as exc:
            reason = str(exc)
            status = "review"
        else:
            grouped = defaultdict(list)
            for expression, _, destination in compiled:
                grouped[destination].append(expression)
            for destination, expressions in grouped.items():
                survey.add_rule(
                    items[-1].question_name,
                    " or ".join(f"({x})" for x in expressions),
                    destination,
                )
            status, reason = "compiled", ""
        for i, rule in enumerate(rules):
            rule = rule if isinstance(rule, dict) else {}
            audit.append(
                dict(
                    block=block.id,
                    qid=owner,
                    source_item=items[-1].question_name if items else "",
                    rule_id=rule.get("SkipLogicID"),
                    predicate=rule.get("Condition"),
                    locator=rule.get("ChoiceLocator") or rule.get("Locator"),
                    target=rule.get("SkipToDestination"),
                    status=status,
                    reason=reason,
                    destination=(
                        (None if compiled[i][2] is EndOfSurvey else compiled[i][2])
                        if status == "compiled"
                        else None
                    ),
                    choice=compiled[i][1] if status == "compiled" else None,
                )
            )
