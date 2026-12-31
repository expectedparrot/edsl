"""Constant-sum matrices and independent text boxes with optional running totals."""

from dataclasses import replace
import re

from ...questions import QuestionBudget, QuestionNumerical
from .choices import choice_definitions, simple_order, static_row_layout
from .logic import boolean_expression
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


def selected_rank_entries(q, raw, name, parent, keys):
    """Reuse each selected option's key and picture on an independent numeric input."""
    fixed = (
        parent.question_type == "checkbox" and parent.min_selections
        and parent.min_selections == parent.max_selections and not parent.exclusive_options
    ) or (parent.question_type == "rank" and parent.num_selections == len(keys))
    if (not fixed or parent.question_options != list(keys.values())
            or not keys or not all(re.fullmatch(r"[0-9]+", cid) for cid in keys)
            or not isinstance(raw.get("Configuration", {}), dict)
            or raw.get("Configuration", {}).keys() - {"QuestionDescriptionOption"}
            or re.search(r"\$\{|\{[{%#]|<(?:img|video|audio|iframe|script|object)\b", q.raw_text, re.I)):
        raise ValueError("Selected rank entries need a fixed-size selection and static prompt")
    heading = display(q.raw_text)
    if not heading:
        raise ValueError("Missing rank entry prompt")
    items, formats, pictures = [], [], []
    for cid, key in keys.items():
        label, marker, nodes = key, "", []
        if getattr(parent, "option_content", None):
            parts = parent.option_content[key]
            if len(parts) != 1 or not isinstance(parts[0], dict) or "field" not in parts[0]:
                raise ValueError("Selected rank entries need one picture per option")
            marker = "![]({{ scenario." + parts[0]["field"] + " }})"
            nodes = [{"tag": "img", "alt": "", **parts[0]}]
            label = "Rank"
        items.append(QuestionNumerical(
            question_name=f"{name}_{cid}",
            question_text="\n".join(t for t in (heading, marker, label) if t),
        ))
        pictures.append(nodes)
        formats.append(dict(type="numeric_row", group=name, heading=heading, label=label,
                            layout="horizontal" if raw["Selector"] == "HR" else "vertical",
                            prefix="", suffix="", show_total=False))
    return items, formats, pictures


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


def _matrix_axis(raw, axis, choices, *, single_column=False):
    entries = raw.get(axis + "s")
    order = raw.get(axis + "Order")
    ids = [c.id for c in choices]
    if (
        not ids or len(ids) != len(set(ids))
        or not isinstance(order, list) or list(map(str, order)) != ids
        or not isinstance(entries, dict) or set(entries) != set(ids)
        or any(not re.fullmatch(r"[0-9]+", key) for key in ids)
        or any(not isinstance(entry, dict) or not isinstance(entry.get("Display"), str)
               or entry.keys() - ({"Display", "InputWidth", "TextEntry"} if single_column else {"Display"})
               or entry.get("TextEntry") not in (None, "false", False, "true", True)
               for entry in entries.values())
    ):
        raise ValueError(f"Constant-sum matrix requires static ordered {axis} IDs")


def shuffled_matrix_budget(q, raw):
    """Only an entire single-column allocation can use a single option draw."""
    return (
        raw.get("SubSelector") == "WVTB" and len(q.scale) == 1 and len(q.choices) > 1
        and q.validation and q.validation.type == "ChoicesTotal"
        and isinstance(raw.get("Choices"), dict)
        and isinstance(raw.get("Randomization"), dict)
        and raw["Randomization"].get("Type") in ("All", "Advanced")
        and static_row_layout(q, raw) == ([c.id for c in q.choices], set())
    )


def fixed_matrix_order(q, raw):
    policy = raw.get("Randomization")
    return (
        not policy or policy == {"TotalRandSubset": ""} or simple_order(policy, "None")
        or (len(q.choices) == 1 and simple_order(policy, "All"))
    )


def _cell_bounds(q, raw, check, config, required_cells):
    """Compile a conjunction of required cell tests, preserving both source axes."""
    custom = check.get("CustomValidation")
    if not isinstance(custom, dict) or custom.keys() - {"Logic", "Message"}:
        raise ValueError("Missing or customized matrix validation")
    message = custom.get("Message")
    if message and (not isinstance(message, dict) or message.get("subMessageID") != "VE_FORCE_RESPONSE"):
        raise ValueError("Customized matrix error message requires review")
    defaults = raw.get("DefaultChoices")
    if defaults and (
        not isinstance(defaults, dict)
        or any(not isinstance(row, dict)
               or any(not isinstance(cell, dict) or set(cell) != {"Value"}
                      or not isinstance(cell["Value"], str) or cell["Value"].strip()
                      for cell in row.values()) for row in defaults.values())
    ):
        raise ValueError("Nonblank matrix defaults require review")
    low = high = None
    if check.get("EnforceRange") == "ON":
        low, high = (source_number(config.get(k)) for k in ("CSSliderMin", "CSSliderMax"))
    cells = {f"q://{q.id}/ChoiceNumericEntryValue/{c.id}/{a.id}" for c in q.choices for a in q.scale}
    bounds = {}

    def term(test):
        locator = test.get("ChoiceLocator")
        source = test.get("QuestionID")
        if (
            test.keys() - {"Type", "LogicType", "QuestionID", "QuestionIDFromLocator",
                           "QuestionIsInLoop", "ChoiceLocator", "LeftOperand", "Operator",
                           "RightOperand", "Description", "Conjuction", "Conjunction"}
            or test.get("Type") != "Expression" or test.get("LogicType") != "Question"
            or not isinstance(source, str) or test.get("QuestionIDFromLocator", source) != source
            or test.get("QuestionIsInLoop") not in (None, "no")
            or not isinstance(locator, str) or not locator.startswith(f"q://{source}/")
            or test.get("LeftOperand", locator) != locator
        ):
            return None
        if source != q.id:
            # Copied questions can repeat a check on a required earlier answer.
            # Its presence is guaranteed, but this cell may still be blank.
            return (locator in required_cells and test.get("Operator") == "NotEmpty"
                    and "RightOperand" not in test)
        if locator not in cells:
            return None
        lo, hi = bounds.get(locator, (low, high))
        op = test.get("Operator")
        if op == "GreaterThanOrEqual":
            value = source_number(test.get("RightOperand"))
            lo = max(lo, value) if lo is not None else value
        elif op == "LessThanOrEqual":
            value = source_number(test.get("RightOperand"))
            hi = min(hi, value) if hi is not None else value
        elif op != "NotEmpty" or "RightOperand" in test:
            return None
        if lo is not None and hi is not None and lo > hi:
            return None
        bounds[locator] = (lo, hi)
        return True

    valid = boolean_expression(custom.get("Logic"), term, lambda op, parts: op == "and" and all(parts))
    if not valid or (bounds and bounds.keys() != cells):
        raise ValueError("Expected independent constraints on every numeric cell")
    if low is not None and low > high:
        raise ValueError("Reversed numeric cell bounds")
    return bounds or dict.fromkeys(cells, (low, high)), bool(bounds)


def _numeric_cells(q, raw, name, check, config, heading, required_cells):
    bounds, required = _cell_bounds(q, raw, check, config, required_cells)
    items, formats = [], []
    for choice in q.choices:
        prompt = "\n".join(filter(None, (heading, display(choice.text))))
        for answer in q.scale:
            lo, hi = bounds[f"q://{q.id}/ChoiceNumericEntryValue/{choice.id}/{answer.id}"]
            label = display(answer.text)
            items.append(QuestionNumerical(
                question_name=name if len(bounds) == 1 else f"{name}_{choice.id}_{answer.id}",
                question_text=f"{prompt}\n{label}", min_value=lo, max_value=hi,
            ))
            formats.append(dict(
                type="numeric_row", group=choice.id, heading=prompt, label=label,
                prefix="", suffix="", layout="vertical" if config.get("Transpose") else "horizontal",
                show_total=raw["SubSelector"] == "WTB",
            ))
    return items, formats, required


def constant_sum_matrix(q, raw, name, required_cells):
    """WTB totals run across a row. WVTB totals run down a column."""
    config = raw.get("Configuration") or {}
    validation = raw.get("Validation") or {}
    check = validation.get("Settings") if isinstance(validation, dict) else None
    custom = isinstance(check, dict) and check.get("Type") == "CustomValidation"
    vertical = raw.get("SubSelector") == "WVTB"
    if (
        raw.get("SubSelector") not in (("WTB", "WOTB") if custom else ("WTB", "WVTB"))
        or not isinstance(check, dict) or set(validation) != {"Settings"}
        or (set(check) - {"Type", "ChoiceTotal", "EnforceRange", "ForceResponse", "ForceResponseType"}
            - ({"CustomValidation"} if custom else set()))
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
        or (not custom and raw.get("DefaultChoices"))
        or not (fixed_matrix_order(q, raw) or shuffled_matrix_budget(q, raw))
        or any(raw.get(k) for k in (
            "AnswerRandomization", "ChoiceRandomization", "QuestionJS",
            "ChoiceDisplayLogic", "AnswerDisplayLogic", "CarryForwardChoices",
            "DynamicChoices", "DynamicChoicesData", "DynamicAnswers", "DynamicAnswersData",
            "Labels", "Language", "GradingData",
        ))
    ):
        raise ValueError("Customized constant-sum matrix requires review")
    _matrix_axis(raw, "Choice", q.choices, single_column=vertical and len(q.scale) == 1)
    _matrix_axis(raw, "Answer", q.scale)
    groups, options = (q.scale, q.choices) if vertical else (q.choices, q.scale)
    heading = display(q.raw_text)
    text = [q.raw_text, *(c.text for c in [*groups, *options])]
    if (
        any(re.search(r"\$e?\{|\{[{%#]|<(?:img|video|audio|iframe|script|object)\b", t, re.I) for t in text)
        or any(not display(c.text) for c in options)
        or (len(groups) > 1 and any(not display(c.text) for c in groups))
        or (not heading and not display(groups[0].text))
    ):
        raise ValueError("Missing or dynamic constant-sum matrix labels")
    if custom:
        return _numeric_cells(q, raw, name, check, config, heading, required_cells)
    # A visible column total need not be an enforced answer constraint.
    if check.get("Type") == "None" and vertical and len(groups) == 1:
        if any(raw["Choices"][c.id].get("TextEntry") in ("true", True) for c in q.choices[:-1]):
            raise ValueError("Expected a trailing numeric write-in")
        column = display(groups[0].text)
        prompt = "\n".join(filter(None, [heading, column]))
        items, formats = numeric_rows(replace(q, raw_text=prompt), {
            **raw, "Selector": "VRTL", "Randomization": None,
            "Configuration": {k: v for k, v in config.items() if k in ("CSSliderMin", "CSSliderMax")},
        }, name)
        return items, formats, False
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
    option_labels = labels(options)
    keys = [f"choice_{c.id}" for c in options] if shuffled_matrix_budget(q, raw) else None
    return [
        QuestionBudget(
            question_name=name if len(groups) == 1 else f"{name}_{group.id}",
            question_text="\n".join(filter(None, [heading, caption])),
            question_options=keys or option_labels,
            option_labels=dict(zip(keys, option_labels, strict=True)) if keys else None,
            budget_sum=total,
        )
        for group, caption in zip(groups, captions, strict=True)
    ], None, False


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
