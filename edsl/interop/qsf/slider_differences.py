"""Bind timed feedback to two single-row sliders with independent score keys."""

import re


_DIFFERENCE = re.compile(
    r"\$e\{\s*gr://(SC_[A-Za-z0-9_]+)/Score\s*-\s*gr://(SC_[A-Za-z0-9_]+)/Score\s*\}"
)


def _inactive_scores(compiler, block):
    """Another arm of one root-level pick-one cannot have contributed points."""
    inactive = set(compiler.deleted_question_ids)
    for draw in compiler.source.flow.children:
        if (
            draw.type != "randomizer" or draw.randomizer.present != 1
            or not compiler.plain_draw(draw)
            or not all(c.type in ("block", "standard") for c in draw.children)
        ):
            continue
        ids = {c.raw.get("ID") for c in draw.children}
        if block.id in ids:
            for other in ids - {block.id}:
                if other in compiler.blocks:
                    inactive.update(
                        e.question_id for e in compiler.blocks[other].elements
                        if e.kind == "question" and compiler.question_placements[e.question_id] == 1
                    )
    return inactive


def _unit_score(raw, category, questions, inactive):
    rows = raw.get("GradingData")
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        return False
    row = rows[0]
    key = row.get("ChoiceID")
    validation = raw.get("Validation")
    settings = validation.get("Settings") if isinstance(validation, dict) else None
    return (
        raw.get("QuestionType") == "Slider" and raw.get("Selector") == "HSLIDER"
        and not any(raw.get(k) for k in ("QuestionJS", "DefaultChoices", "DisplayLogic", "InPageDisplayLogic"))
        and isinstance(settings, dict) and settings.get("Type") == "None"
        and settings.get("ForceResponse") in ("ON", "RequestResponse")
        and row.get("GradeAsWeight") is True and row.get("Grades") == {category: "1"}
        and isinstance(key, str) and raw.get("ChoiceOrder") == [key]
        and isinstance(raw.get("Choices"), dict) and list(raw["Choices"]) == [key]
        and isinstance(raw.get("Configuration"), dict)
        and {"CSSliderMin", "CSSliderMax"} <= raw["Configuration"].keys()
        and sum(
            category in str(q.get("GradingData", ""))
            for qid, q in questions.items() if qid not in inactive
        ) == 1
    )


def slider_difference(rule, owner, previous, timer_targets, compiler, block):
    """Recognize a feedback page displaying exactly current score minus baseline."""
    if (
        not compiler or compiler.duplicate_qids or compiler.scripted
        or compiler.block_placements[block.id] != 1
        or rule.get("Condition") != "GreaterThan" or len(previous) != 1
        or not isinstance(rule.get("SkipToDestination"), str)
        or not isinstance(rule.get("Value"), str)
    ):
        return
    questions = compiler.raw
    companion = timer_targets.get(rule["SkipToDestination"])
    text = questions.get(companion, {}).get("QuestionText")
    if (
        not isinstance(text, str) or text.count("$e{") != 1
        or questions[companion].get("QuestionJS") or compiler.question_placements[companion] != 1
    ):
        return
    match = _DIFFERENCE.search(text)
    if not match or match[1] == match[2]:
        return
    ref, = previous
    prior = ref.split("/")[2]
    after, before = questions[owner], questions[prior]
    inactive = _inactive_scores(compiler, block)
    if not (
        _unit_score(after, match[1], questions, inactive)
        and _unit_score(before, match[2], questions, inactive)
    ):
        return
    if (
        list(after["Choices"].values()) != list(before["Choices"].values())
        or after.get("Labels") != before.get("Labels")
        or any(after["Configuration"].get(k) != before["Configuration"].get(k)
               for k in ("CSSliderMin", "CSSliderMax", "NumDecimals", "SnapToGrid"))
    ):
        return
    evidence = dict(current_score=match[1], prior_score=match[2], prior_qid=prior, prior_locator=ref)
    if rule["Value"] != ref:
        # Never reinterpret a live source, an absent ID or a different slider row.
        stale = re.fullmatch(r"\$\{q://(QID[0-9]+)/TotalSum\}", rule["Value"])
        if not stale or stale[1] not in compiler.deleted_question_ids:
            return
        if any(q["Validation"]["Settings"]["ForceResponse"] != "ON" for q in (before, after)):
            return
        if questions.get(stale[1], {}).get("QuestionType") != "MC":
            return
        evidence["inferred_from"] = rule["Value"]
    return evidence, match[0]


def feedback_text(text, token, current, prior):
    guard = " and ".join(
        f"{key} is defined and {key}.answer is number" for key in (current, prior)
    )
    expression = f"{current}.answer - {prior}.answer if {guard} else ''"
    return text.replace(token, "{{ " + expression + " }}")
