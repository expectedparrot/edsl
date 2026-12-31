"""Evidence for broken question references in exported screening rules."""

import re

from .logic import inactive_question_test
from .questions import display


def missing_entry(test):
    """Contains needs a nonempty submitted string, even in an OR group."""
    value = test.get("RightOperand")
    if (
        test.get("Type") == "Expression"
        and test.get("LogicType") == "EmbeddedField"
        and test.get("Operator") == "Contains"
        and isinstance(value, str)
        and isinstance(test.get("LeftOperand"), str)
        and test["LeftOperand"].strip()
        and test.get("_HiddenExpression", False) is False
        and not test.keys()
        - {
            "Type",
            "LogicType",
            "LeftOperand",
            "Operator",
            "RightOperand",
            "Description",
            "Conjunction",
            "Conjuction",
            "_HiddenExpression",
        }
    ):
        match = re.fullmatch(r"\$\{q://(QID[0-9]+)/ChoiceTextEntryValue\}", value)
        return match[1] if match else None


def numeric_equality(test, compiler):
    """A missing answer cannot equal a positive integer, even with blank-to-zero coercion."""
    source = test.get("QuestionID")
    locator = test.get("ChoiceLocator")
    value = test.get("RightOperand")
    if (
        test.get("Type") == "Expression"
        and test.get("LogicType") == "Question"
        and test.get("Operator") == "EqualTo"
        and isinstance(source, str)
        and re.fullmatch(r"QID[0-9]+", source)
        and test.get("QuestionIDFromLocator") == source
        and isinstance(locator, str)
        and re.fullmatch(rf"q://{source}/ChoiceNumericEntryValue/[1-9][0-9]*", locator)
        and test.get("LeftOperand") == locator
        and test.get("_HiddenExpression", False) is False
        and compiler.valid_entry_locator(test, source, locator)
        and isinstance(value, str)
        and re.fullmatch(r"[1-9][0-9]*", value)
    ):
        return source


def radio_source(test, compiler):
    """Require an ordinary single-answer menu and two identical locators."""
    if test.get("Operator") != "NotSelected":
        return None
    qid = inactive_question_test(dict(test, Operator="Selected"))
    if not qid or qid in compiler.duplicate_qids or qid in compiler.copied_banks:
        return None
    raw = compiler.raw.get(qid, {})
    choices = raw.get("Choices")
    order = raw.get("ChoiceOrder")
    if (
        raw.get("QuestionType") != "MC"
        or raw.get("QuestionID") != qid
        or raw.get("Selector") not in ("SAVR", "SAHR")
        or not isinstance(choices, dict)
        or not choices
        or not isinstance(order, list)
        or len(order) != len(choices)
        or set(map(str, order)) != set(choices)
        or any(
            raw.get(k)
            for k in (
                "DynamicChoices",
                "DynamicChoicesData",
                "CarryForwardChoices",
                "DefaultChoices",
                "ChoiceDisplayLogic",
            )
        )
        or any(
            not isinstance(v, dict)
            or not isinstance(v.get("Display"), str)
            or v.get("DisplayLogic")
            or v.get("TextEntry")
            for v in choices.values()
        )
    ):
        return None
    return qid, test["ChoiceLocator"].rsplit("/", 1)[1]


def renumbered_radio(test, raw, old):
    """Recover a former ordinal only when the editor independently names the same option."""
    choices = raw["Choices"]
    ids = list(map(str, raw["ChoiceOrder"]))
    size = len(ids)
    validation = raw.get("Validation")
    settings = validation.get("Settings") if isinstance(validation, dict) else None
    if not isinstance(settings, dict) or settings.get("ForceResponse") != "ON":
        return None
    if (
        size < 2
        or old not in {str(i) for i in range(1, size + 1)}
        or ids != [str(i) for i in range(size + 1, 2 * size + 1)]
        or raw.get("RecodeValues") != {i: i for i in ids}
        or raw.get("Randomization")
        or raw.get("DisplayLogic")
        or not isinstance(test.get("Description"), str)
        or not isinstance(raw.get("QuestionDescription"), str)
    ):
        return None
    spans = re.fullmatch(
        r'\s*<span class="ConjDesc">If</span>\s*'
        r'<span class="QuestionDesc">([^<>]+)</span>\s*'
        r'<span class="LeftOpDesc">([^<>]+)</span>\s*'
        r'Is\s+<span class="OpDesc">Not Selected</span>\s*',
        test["Description"],
    )
    if not spans or not spans[1].strip() or not spans[2].strip():
        return None
    if display(spans[1]).split() != display(raw["QuestionDescription"]).split():
        return None
    new = ids[int(old) - 1]
    label = display(spans[2])
    if label and [k for k, v in choices.items() if display(v["Display"]) == label] == [new]:
        return new


def screening_test(compiler, test, preceding):
    """Return a predicate and its evidence for a closed question inventory."""
    # A missing string cannot pass the nonempty needle check
    # in piped_contains. Do not infer this from a failed import.
    numeric = numeric_equality(test, compiler)
    source = numeric or missing_entry(test)
    if (
        source
        and source not in compiler.raw
        and source not in compiler.questions
        and source not in compiler.duplicate_qids
        and not compiler.question_placements[source]
    ):
        reason = "missing_numeric_entry" if numeric else "missing_entry"
        return "False", (source, reason, None, None)
    radio = radio_source(test, compiler)
    if radio:
        source, old = radio
        raw = compiler.raw[source]
        if (
            source in compiler.deleted_question_ids
            and not compiler.question_placements[source]
            and old in raw["Choices"]
        ):
            # Guarded NotSelected also requires a visit. A
            # trash-only radio item has no visit on any path.
            return "False", (source, "deleted_radio", old, None)
        if (
            source in compiler.earlier_answers
            and compiler.question_placements[source] == 1
            and (new := renumbered_radio(test, raw, old))
        ):
            path = f"q://{source}/SelectableChoice/{new}"
            match = compiler.condition_test(
                dict(test, LeftOperand=path, ChoiceLocator=path),
                flow_branch=True,
                preceding=preceding,
            )
            if match:
                return match, (source, "renumbered_radio", old, new)


def display_only_selection(compiler, test):
    """A static text page has no selectable answer, even when actually seen."""
    qid = inactive_question_test(test)
    if (
        not qid
        or test["Operator"] != "Selected"
        or not compiler.closed_inventory
        or qid in compiler.duplicate_qids
        or compiler.question_placements[qid] != 1
    ):
        return None
    raw = compiler.raw.get(qid, {})
    if (
        raw.get("QuestionID") == qid
        and raw.get("QuestionType") == "DB"
        and raw.get("Selector") == "TB"
        and raw.get("ChoiceOrder") == []
        and not any(
            raw.get(k)
            for k in (
                "Choices",
                "DefaultChoices",
                "Answers",
                "DynamicChoices",
                "DynamicChoicesData",
                "CarryForwardChoices",
            )
        )
    ):
        return qid
