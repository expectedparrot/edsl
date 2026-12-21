"""Recognize bounded, ordered attempts that end on a displayed success message."""

from copy import deepcopy
from dataclasses import replace

from ...surveys.base import EndOfSurvey
from ...surveys.qsf_parser import BlockElement
from .logic import boolean_expression
from .questions import display
from .randomization import uses_source_order
from .skips import skip_statements
from .treatment import numeric_field_predicate


def _terms(raw):
    terms = []

    def collect(test):
        terms.append(test)
        return "True"

    return terms if boolean_expression(raw.get("DisplayLogic"), collect) else []


def _matches(test, source, op, scope="current"):
    entry = op == "EqualTo"
    base = f"q://{source}/"
    target = "evaluateAllInArrayFunction" if scope != "current" else "none"
    expected = dict(
        Type="Expression",
        LogicType="Question",
        QuestionID=source,
        QuestionIsInLoop="yes",
        LoopAndMergeLoops=scope,
        LoopTarget=target,
        ChoiceLocator=base + ("ChoiceTextEntryValue" if entry else "DisplayableQuestion/1"),
        LeftOperand=base + ("ChoiceTextEntryValue" if entry else "QuestionDisplayed"),
        Operator=op,
    )
    if target != "none":
        expected["FunctionName"] = target
    if entry:
        expected["RightOperand"] = test.get("RightOperand")
        if not numeric_field_predicate(dict(Operator=op, RightOperand=test.get("RightOperand")), "x"):
            return False
    return (
        test.get("QuestionIDFromLocator", source) == source
        and {
            k: v
            for k, v in test.items()
            if k
            not in {
                "QuestionIDFromLocator",
                "Description",
                "Conjunction",
                "Conjuction",
            }
        }
        == expected
    )


def retry_plan(compiler, block):
    """Prove the gate, its exit and every dependent display before rewriting."""
    elements = block.elements
    options = block.raw.get("Options") or {}
    spec = options.get("LoopingOptions")
    if (
        len(elements) < 3
        or not skip_statements(elements[0])
        or options.get("Looping") != "Static"
        or not isinstance(spec, dict)
        or spec.get("Randomization", "None") != "None"
        or not uses_source_order(block)
        or block.id not in compiler.ordered_blocks
        or compiler.block_placements[block.id] != 1
        or any(
            e.kind != "question"
            or compiler.question_placements[e.question_id] != 1
            or e.question_id in compiler.loop_specific_sources
            or compiler.raw.get(e.question_id, {}).get("InPageDisplayLogic")
            for e in elements
        )
        or any(skip_statements(e) for e in elements[1:])
    ):
        return None
    gate, *entries, success = [e.question_id for e in elements]
    rules = skip_statements(elements[0])
    if len(rules) != 1 or not isinstance(rules[0], dict):
        return None
    rule = {
        k: v
        for k, v in rules[0].items()
        if k not in {"SkipLogicID", "Description", "SkipToDescription"}
    }
    if rule != dict(
        QuestionID=gate,
        ChoiceLocator=f"q://{gate}/DisplayableQuestion/1",
        Locator=f"q://{gate}/ChoiceDisplayed",
        Condition="NotDisplayed",
        SkipToDestination="ENDOFBLOCK",
    ):
        return None
    raw = compiler.raw
    for key in (gate, success):
        question = raw.get(key, {})
        if (question.get("QuestionType"), question.get("Selector")) != ("DB", "TB"):
            return None
    for key in entries:
        question = raw.get(key, {})
        validation = question.get("Validation") or {}
        settings = validation.get("Settings") if isinstance(validation, dict) else None
        terms = _terms(question)
        if (
            (question.get("QuestionType"), question.get("Selector")) != ("TE", "SL")
            or not isinstance(settings, dict)
            or settings.get("Type") != "ContentType"
            or settings.get("ContentType") != "ValidNumber"
            or settings.get("ForceResponse") != "ON"
            or len(terms) != 1
            or not _matches(terms[0], gate, "Displayed")
        ):
            return None
    tests = _terms(raw[success])
    if len(tests) != len(entries) or not all(
        _matches(t, key, "EqualTo") for t, key in zip(tests, entries)
    ):
        return None
    tests = _terms(raw[gate])
    if len(tests) != 1:
        return None
    test = tests[0]
    scope = test.get("LoopAndMergeLoops")
    if (
        not isinstance(scope, str)
        or not scope.endswith(",all")
        or not _matches(test, success, "NotDisplayed", scope)
    ):
        return None
    plan = dict(gate=gate, entries=entries, success=success)
    other = scope[:-4]
    if other != block.id:
        # A copied block may retain the table ID while both locators and
        # the editor caption name its own unique success message.
        witness = compiler.blocks.get(other)
        if not witness or (witness.raw.get("Options") or {}).get("LoopingOptions") != spec:
            return None
        original = next(
            (
                a["retry"]
                for a in compiler.assignments
                if a.get("block_id") == other
                and a.get("retry")
                and not a["retry"].get("referenced_block")
            ),
            None,
        )
        if not isinstance(test.get("Description"), str):
            return None
        caption = display(test["Description"])
        local = display(raw[success].get("QuestionText") or "")
        if (
            not original
            or len(original["entries"]) != len(entries)
            or not local
            or local + " (All Loops)" not in caption
            or local == display(raw[original["success"]].get("QuestionText") or "")
        ):
            return None
        plan["referenced_block"] = other
    return plan


def retry_pages(block):
    first, *inputs, last = block.elements
    first = replace(first, raw={k: v for k, v in first.raw.items() if k != "SkipLogic"})
    boundary = BlockElement("page_break", None, {"Type": "Page Break"})
    return replace(block, elements=[first, boundary, *inputs, boundary, last])


def retry_question(raw, qid, plan, row_key):
    # Entry into the attempt proves the opener is visible. Each success
    # page exits the entire loop, so no later attempt can follow it.
    if qid != plan["success"]:
        return {k: v for k, v in raw.items() if k != "DisplayLogic"}

    logic = deepcopy(raw["DisplayLogic"])
    for test in _terms({"DisplayLogic": logic}):
        virtual = f"{test['QuestionID']}_loop_{row_key}"
        locator = f"q://{virtual}/ChoiceTextEntryValue"
        test.update(
            QuestionID=virtual,
            QuestionIDFromLocator=virtual,
            QuestionIsInLoop="no",
            ChoiceLocator=locator,
            LeftOperand=locator,
        )
        for key in ("Description", "LoopAndMergeLoops", "LoopTarget"):
            test.pop(key, None)
    return dict(raw, DisplayLogic=logic)


def install_retry_exits(survey, plan, moving_starts):
    rows = list(plan["rows"].values())
    names = survey.question_names
    if any(len(row["questions"]) != len(plan["retry"]["entries"]) + 2 for row in rows):
        return False
    end = names.index(rows[-1]["questions"][-1]) + 1
    target = names[end] if end < len(names) else EndOfSurvey
    if target is not EndOfSurvey and target in moving_starts:
        return False
    for row in rows[:-1]:
        survey.add_rule(row["questions"][-1], "True", target)
    return True
