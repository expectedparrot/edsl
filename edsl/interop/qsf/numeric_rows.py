"""Independent constant-sum text boxes, with optional display of a running total."""

import re

from ...questions import QuestionNumerical
from .choices import choice_definitions, simple_order
from .questions import display, source_number


def independent_numbers(raw):
    if raw.get("QuestionType") != "CS" or not isinstance(raw.get("Validation"), dict):
        return False
    validation = raw["Validation"].get("Settings")
    return (
        isinstance(validation, dict)
        and raw.get("Selector") in ("VR", "HR", "VRTL")
        and raw.get("SubSelector") == "TX"
        and validation.get("Type") == "None"
    )


def numeric_rows(q, raw, name):
    """Preserve the row ID as the answer key even when the rows shuffle."""
    config = raw.get("Configuration") or {}
    check = raw["Validation"]["Settings"]
    policy = raw.get("Randomization")
    choices = choice_definitions(raw)
    ids = [c.id for c in q.choices]
    if (
        not ids or len(set(ids)) != len(ids) or set(ids) != set(choices)
        or not isinstance(raw.get("ChoiceOrder"), list)
        or ids != [str(key) for key in raw["ChoiceOrder"]]
        or any(not re.fullmatch(r"[0-9]+", cid) for cid in ids)
        or not isinstance(config, dict)
        or set(config) - {"QuestionDescriptionOption", "CSSliderMin", "CSSliderMax",
                          "GridLines", "NumDecimals", "TextPosition"}
        or set(raw["Validation"]) != {"Settings"}
        or set(check) - {"Type", "EnforceRange", "ChoiceTotal", "ForceResponse", "ForceResponseType"}
        or check.get("EnforceRange", "OFF") not in ("OFF", "ON")
        or check.get("ForceResponse", "OFF") not in ("OFF", "ON", "RequestResponse")
        or check.get("ForceResponseType", "ON") not in ("ON", "OFF", "RequestResponse")
        or any(raw.get(k) for k in (
            "DefaultChoices", "QuestionJS", "DynamicChoices", "DynamicChoicesData",
            "ChoiceDisplayLogic", "DynamicAnswers", "DynamicAnswersData",
        ))
        or any(not isinstance(c, dict) or c.keys() - {"Display", "TextEntry", "InputWidth", "TextEntryLength"}
               for c in choices.values())
        or (policy and not any(simple_order(policy, kind) for kind in ("None", "All")))
    ):
        raise ValueError("Unsupported constant-sum text entry or order settings")
    # ChoiceTotal can persist after the author disables validation. Only
    # EnforceRange controls the bounds on each individual text box.
    low = high = None
    if check.get("EnforceRange") == "ON":
        low, high = (source_number(config.get(k)) for k in ("CSSliderMin", "CSSliderMax"))
        if high < low:
            raise ValueError("Reversed numeric row bounds")
    symbol = raw.get("ClarifyingSymbolType", "None")
    unit = raw.get("ClarifyingSymbol") if symbol != "None" else ""
    if symbol not in ("Before", "After", "None") or not isinstance(unit, str):
        raise ValueError("Unsupported numeric row unit")
    if symbol != "None" and not unit.strip():
        raise ValueError("Missing numeric row unit")
    prefix = unit if symbol == "Before" else ""
    suffix = unit if symbol == "After" else ""
    text = [q.raw_text, unit, *(c.text for c in q.choices)]
    if any(re.search(r"\$\{|\{[{%#]|<(?:img|video|audio|iframe|script|object)\b", t, re.I) for t in text):
        raise ValueError("Numeric rows require static text")
    heading = display(q.raw_text)
    labels = [display(c.text) for c in q.choices]
    if any(not label for label in labels) and (len(ids) != 1 or not heading):
        raise ValueError("Missing numeric row label")
    items, formats = [], []
    for cid, label in zip(ids, labels):
        prompt = "\n".join(t for t in (heading, label, unit) if t)
        items.append(QuestionNumerical(
            question_name=name if len(ids) == 1 else f"{name}_{cid}",
            question_text=prompt, min_value=low, max_value=high,
        ))
        formats.append(dict(
            type="numeric_row", group=name, heading=heading if label else "",
            label=label or heading, prefix=prefix, suffix=suffix,
            layout="horizontal" if raw["Selector"] == "HR" else "vertical",
            show_total=raw["Selector"] == "VRTL",
        ))
    return items, formats
