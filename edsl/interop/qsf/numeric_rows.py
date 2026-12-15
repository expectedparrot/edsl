"""Constant-sum matrices and independent text boxes with optional running totals."""

from dataclasses import replace
import re

from ...questions import QuestionBudget, QuestionNumerical
from .choices import choice_definitions, simple_order
from .questions import display, labels, source_number, text_box_config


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


def independent_scales(raw):
    """Only a disabled total permits each bar to move independently."""
    if raw.get("QuestionType") != "CS" or raw.get("Selector") not in ("HBAR", "HSLIDER"):
        return False
    validation = raw.get("Validation")
    check = validation.get("Settings") if isinstance(validation, dict) else None
    config = raw.get("Configuration")
    choices = raw.get("Choices")
    return (
        isinstance(check, dict) and set(validation) == {"Settings"}
        and check.get("Type") == "None" and check.get("EnforceRange") in (None, "OFF")
        and not check.keys() - {"Type", "EnforceRange", "ForceResponse", "ForceResponseType"}
        and check.get("ForceResponse", "OFF") in ("ON", "OFF")
        and check.get("ForceResponseType", "ON") in ("ON", "OFF")
        and isinstance(config, dict)
        and not config.keys() - {"CSSliderMin", "CSSliderMax", "GridLines", "NumDecimals",
                                 "ShowValue", "CustomStart", "SliderStartPositions",
                                 "CenterLabels", "QuestionDescriptionOption", "SnapToGrid"}
        and all(type(config[k]) is bool for k in ("CustomStart", "ShowValue", "CenterLabels", "SnapToGrid")
                if k in config)
        and (not config.get("CustomStart") or isinstance(config.get("SliderStartPositions"), dict))
        and isinstance(choices, dict) and bool(choices) and isinstance(raw.get("ChoiceOrder"), list)
        and sorted(map(str, raw["ChoiceOrder"])) == sorted(choices)
        and all(re.fullmatch(r"[0-9]+", key) and isinstance(row, dict)
                and not row.keys() - {"Display", "TextEntryLength"} and display(row.get("Display"))
                for key, row in choices.items())
        and raw.get("ClarifyingSymbolType") in (None, "None")
        and not any(raw.get(k) for k in ("DefaultChoices", "DynamicChoices", "DynamicChoicesData",
            "ChoiceDisplayLogic", "Randomization", "QuestionJS", "Language", "ClarifyingSymbol"))
        and not re.search(r"\$e?\{|\{[{%#]|<(?:img|video|audio|iframe|script|object)\b",
                          str((raw.get("QuestionText"), choices, raw.get("Labels"))), re.I)
    )


def numeric_rows(q, raw, name, *, prompt=None):
    """Preserve the row ID as the answer key even when the rows shuffle."""
    config = text_box_config(raw)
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
    text = [q.raw_text if prompt is None else "", unit, *(c.text for c in q.choices)]
    if any(re.search(r"\$\{|\{[{%#]|<(?:img|video|audio|iframe|script|object)\b", t, re.I) for t in text):
        raise ValueError("Numeric rows require static text")
    heading = display(q.raw_text) if prompt is None else prompt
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


def _matrix_axis(raw, axis, choices):
    entries = raw.get(axis + "s")
    order = raw.get(axis + "Order")
    ids = [c.id for c in choices]
    if (
        not ids or len(ids) != len(set(ids))
        or not isinstance(order, list) or list(map(str, order)) != ids
        or not isinstance(entries, dict) or set(entries) != set(ids)
        or any(not re.fullmatch(r"[0-9]+", key) for key in ids)
        or any(not isinstance(entry, dict) or set(entry) != {"Display"}
               or not isinstance(entry["Display"], str) for entry in entries.values())
    ):
        raise ValueError(f"Constant-sum matrix requires static ordered {axis} IDs")


def fixed_matrix_order(q, raw):
    policy = raw.get("Randomization")
    return (
        not policy or simple_order(policy, "None")
        or (len(q.choices) == 1 and simple_order(policy, "All"))
    )


def constant_sum_matrix(q, raw, name):
    """WTB totals run across a row. WVTB totals run down a column."""
    config = raw.get("Configuration") or {}
    validation = raw.get("Validation") or {}
    check = validation.get("Settings") if isinstance(validation, dict) else None
    vertical = raw.get("SubSelector") == "WVTB"
    if (
        raw.get("SubSelector") not in ("WTB", "WVTB")
        or not isinstance(check, dict) or set(validation) != {"Settings"}
        or set(check) - {"Type", "ChoiceTotal", "EnforceRange", "ForceResponse", "ForceResponseType"}
        or check.get("ForceResponse", "OFF") not in ("ON", "OFF")
        or check.get("ForceResponseType", "ON") not in ("ON", "OFF")
        or check.get("EnforceRange", "OFF") not in ("ON", "OFF")
        or not isinstance(config, dict)
        or set(config) - {
            "QuestionDescriptionOption", "TextPosition", "ChoiceColumnWidth",
            "ChoiceColumnWidthPixels", "RepeatHeaders", "MobileFirst",
            "CSSliderMin", "CSSliderMax", "Transpose",
        }
        or config.get("Transpose") not in (None, "transposeTable")
        or raw.get("ClarifyingSymbolType") not in (None, "None")
        or not fixed_matrix_order(q, raw)
        or any(raw.get(k) for k in (
            "AnswerRandomization", "ChoiceRandomization", "DefaultChoices", "QuestionJS",
            "ChoiceDisplayLogic", "AnswerDisplayLogic", "CarryForwardChoices",
            "DynamicChoices", "DynamicChoicesData", "DynamicAnswers", "DynamicAnswersData",
            "Labels", "Language", "GradingData",
        ))
    ):
        raise ValueError("Customized constant-sum matrix requires review")
    _matrix_axis(raw, "Choice", q.choices)
    _matrix_axis(raw, "Answer", q.scale)
    groups, options = (q.scale, q.choices) if vertical else (q.choices, q.scale)
    heading = display(q.raw_text)
    text = [q.raw_text, *(c.text for c in [*groups, *options])]
    if (
        any(re.search(r"\$\{|\{[{%#]|<(?:img|video|audio|iframe|script|object)\b", t, re.I) for t in text)
        or any(not display(c.text) for c in options)
        or (len(groups) > 1 and any(not display(c.text) for c in groups))
        or (not heading and not display(groups[0].text))
    ):
        raise ValueError("Missing or dynamic constant-sum matrix labels")
    # A visible column total need not be an enforced answer constraint.
    if check.get("Type") == "None" and vertical and len(groups) == 1:
        column = display(groups[0].text)
        prompt = "\n".join(filter(None, [heading, column]))
        return numeric_rows(replace(q, raw_text=prompt), {
            **raw, "Selector": "VRTL", "Randomization": None,
            "Configuration": {k: v for k, v in config.items() if k in ("CSSliderMin", "CSSliderMax")},
        }, name)
    if check.get("Type") != "ChoicesTotal":
        raise ValueError("Unsupported constant-sum matrix validation")
    total = source_number(check.get("ChoiceTotal"))
    if not isinstance(total, int) or not 0 < total <= 2**53 - 1:
        raise ValueError("Expected a positive whole matrix total")
    if check.get("EnforceRange") == "ON" and (
        source_number(config.get("CSSliderMin")) != 0
        or source_number(config.get("CSSliderMax")) < total
    ):
        raise ValueError("Additional matrix entry bounds require review")
    captions = labels(groups) if len(groups) > 1 else [display(groups[0].text)]
    return [
        QuestionBudget(
            question_name=name if len(groups) == 1 else f"{name}_{group.id}",
            question_text="\n".join(filter(None, [heading, caption])),
            question_options=labels(options),
            budget_sum=total,
        )
        for group, caption in zip(groups, captions, strict=True)
    ], None


def budget_cells(question, items, *, vertical):
    """Keep source IDs after name collision handling and label disambiguation."""
    groups, options = (
        (question.scale, question.choices) if vertical else (question.choices, question.scale)
    )
    return {
        item.question_name: [
            {"choice_id": option.id if vertical else group.id,
             "answer_id": group.id if vertical else option.id, "option": label}
            for option, label in zip(options, item.question_options, strict=True)
        ]
        for group, item in zip(groups, items, strict=True)
    }
