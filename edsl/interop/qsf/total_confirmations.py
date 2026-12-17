"""Archive deleted allocation forms that need an explicit arithmetic repair."""

from copy import deepcopy
from dataclasses import dataclass
import re

from .questions import display
from .scale_templates import _static


def _labels(raw):
    order = list(map(str, raw["ChoiceOrder"]))
    choices = raw["Choices"]
    if not isinstance(choices, dict) or sorted(order) != sorted(choices) or len(order) < 2:
        raise ValueError("Expected ordered choices")
    result = {}
    for key in order:
        item = choices[key]
        if not re.fullmatch(r"[1-9]\d*", key) or set(item) != {"Display"}:
            raise ValueError("Expected plain choice labels")
        label = item["Display"]
        if not isinstance(label, str) or not _static(label) or not label or display(label) != label:
            raise ValueError("Expected plain choice labels")
        result[key] = label
    if len(set(result.values())) != len(result):
        raise ValueError("Expected unique choice labels")
    return result


def _terms(logic, count):
    group = logic["0"]
    if (logic != {"0": group, "Type": "BooleanExpression"}
            or group["Type"] != "If" or set(group) != {"Type", *map(str, range(count))}):
        raise ValueError("Expected one condition group")
    terms = []
    for i in range(count):
        term = group[str(i)].copy()
        term.pop("Description", None)
        if i and term.pop("Conjuction") != "Or":
            raise ValueError("Expected alternative conditions")
        qid = term["QuestionID"]
        path = term["LeftOperand"]
        if (term.pop("LogicType") != "Question" or term.pop("Type") != "Expression"
                or term.pop("QuestionIsInLoop", "no") != "no"
                or term.pop("ChoiceLocator") != path or term.pop("QuestionIDFromLocator") != qid
                or set(term) - {"QuestionID", "LeftOperand", "Operator", "RightOperand"}):
            raise ValueError("Inconsistent question locator")
        terms.append(term)
    return terms


def _pair(slider, confirm):
    """Require both validators and the inverse visibility condition to agree."""
    common = {"QuestionID", "DataExportTag", "QuestionText", "QuestionType", "Selector",
              "QuestionDescription", "Choices", "ChoiceOrder", "Validation", "Language",
              "DefaultChoices", "GradingData", "Configuration"}
    a, b = slider["QuestionID"], confirm["QuestionID"]
    if (a == b or not all(re.fullmatch(r"QID\d+", k) for k in (a, b))
            or slider["QuestionType"] != "CS" or slider["Selector"] != "HSLIDER"
            or confirm["QuestionType"] != "MC" or confirm["Selector"] != "SAVR"
            or confirm["SubSelector"] != "TX"
            or slider.keys() - common - {"Labels"}
            or confirm.keys() - common - {"SubSelector", "InPageDisplayLogic"}
            or any(q.get(key) for q in (slider, confirm) for key in ("Language", "DefaultChoices", "GradingData"))
            or confirm["Configuration"].keys() - {"QuestionDescriptionOption"}):
        raise ValueError("Expected a plain slider and confirmation")
    config = slider["Configuration"]
    maximum = config["CSSliderMax"]
    if (config.keys() - {"QuestionDescriptionOption", "CSSliderMin", "CSSliderMax", "GridLines",
                        "NumDecimals", "ShowValue", "CustomStart"}
            or config["CSSliderMin"] != 0 or type(maximum) is not int or not 0 < maximum < 2**31
            or config["NumDecimals"] not in (0, "0") or config["ShowValue"] is not True
            or config.get("CustomStart") or type(config["GridLines"]) is not int or config["GridLines"] < 0
            or any(v != {"Display": f"Click to write Label {k}"} for k, v in slider.get("Labels", {}).items())):
        raise ValueError("Expected bounded whole-number sliders")
    rows, options = _labels(slider), _labels(confirm)
    if len(rows) != 3:
        raise ValueError("Expected three amounts")
    pairs = []
    for raw in (slider, confirm):
        settings = raw["Validation"]["Settings"]
        custom = settings["CustomValidation"]
        if (set(raw["Validation"]) != {"Settings"} or settings["Type"] != "CustomValidation"
                or settings.keys() - {"Type", "CustomValidation", "ForceResponse", "ForceResponseType", "EnforceRange"}
                or settings.get("ForceResponse", "OFF") != "OFF" or settings.get("EnforceRange") is not None
                or custom.keys() - {"Logic", "Message"}):
            raise ValueError("Unexpected validation")
        pairs.append(_terms(custom["Logic"], 2))
    equal, selected = pairs[0]
    visibility = confirm["InPageDisplayLogic"].copy()
    if (pairs[1] != [selected, equal] or visibility.pop("inPage") is not True
            or _terms(visibility, 1) != [dict(equal, Operator="NotEqualTo")]
            or equal["QuestionID"] != a or equal["Operator"] != "EqualTo"
            or selected["QuestionID"] != b or selected["Operator"] != "Selected"
            or "RightOperand" in selected):
        raise ValueError("Expected complementary visibility and mirrored validators")
    approved, = [k for k in options if selected["LeftOperand"] == f"q://{b}/SelectableChoice/{k}"]
    path = f"q://{a}/ChoiceNumericEntryValue/"
    first, = [k for k in rows if equal["LeftOperand"] == path + k]
    for raw in (slider, confirm):
        text = raw["QuestionText"]
        token = "${" + path + first + "}"
        if text.count(token) != 1 or not _static(text.replace(token, "")):
            raise ValueError("Expected a single same-page pipe")
    match = re.fullmatch(
        r"\$e\{\s*(\d+)\s*-\s*" + re.escape(path) + r"(\d+)\s*-\s*(q://(QID\d+)/ChoiceNumericEntryValue/\d+)\s*\}",
        equal["RightOperand"],
    )
    if not match:
        raise ValueError("Expected a subtraction of two entries")
    total, second, missing, other = match.groups()
    if other in (a, b) or second not in rows or first == second or not 0 < int(total) <= 3 * maximum:
        raise ValueError("Expected one external entry")
    remaining, = rows.keys() - {first, second}
    return dict(total=int(total), invalid_source=other, invalid_locator=missing,
                replacement_candidate=path + remaining, accept_choice=approved)


def confirmation_inputs(template):
    try:
        result = _pair(template["slider"], template["confirmation"])
        source = template["invalid_source"]
        if (source["QuestionID"] != result["invalid_source"] or source["QuestionType"] != "MC"
                or source.get("Choices") not in ([], {}) or source.get("DynamicChoices")):
            raise ValueError("Expected an empty multiple-choice source")
        return result
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ValueError("Expected a deleted total confirmation with one invalid numeric source") from exc


def deleted_total_confirmations(compiler, discarded, locations, active):
    if compiler.scripted:
        return {}
    result = {}
    for block in compiler.source.blocks:
        if block.type != "trash":
            continue
        for left, right in zip(block.elements, block.elements[1:]):
            if left.kind != "question" or right.kind != "question":
                continue
            a, b = left.question_id, right.question_id
            if any(k not in discarded or k in active or k in compiler.duplicate_qids or len(locations[k]) != 1
                   or discarded[k].raw != {"Type": "Question", "QuestionID": k} for k in (a, b)):
                continue
            slider, confirm = compiler.raw.get(a, {}), compiler.raw.get(b, {})
            if slider.get("Selector") != "HSLIDER":
                continue
            try:
                details = _pair(slider, confirm)
                other = details["invalid_source"]
                if other in compiler.duplicate_qids or other not in active:
                    continue
                template = dict(slider=slider, confirmation=confirm, invalid_source=compiler.raw[other])
                confirmation_inputs(template)
            except (KeyError, TypeError, AttributeError, ValueError):
                continue
            result[a] = deepcopy(template)
    return result


@dataclass
class RestoredConfirmation:
    survey: object
    humanize_schema: dict
    row_questions: dict[str, str]


def restore_total_confirmation(template, *, replacement, slider_prompt, confirmation_prompt):
    """Build a separate grouped survey after reviewing the row and both same-page prompts."""
    from edsl import QuestionMultipleChoice, QuestionNumerical, Survey
    from edsl.coop.coop_humanize_schema import validate_humanize_schema
    from edsl.surveys.in_page_conditions import IntegerTotal, choice_skip_expression

    inputs = confirmation_inputs(template)
    if replacement != {inputs["invalid_locator"]: inputs["replacement_candidate"]}:
        raise ValueError("Explicitly bind the invalid locator to the remaining slider row")
    for text in (slider_prompt, confirmation_prompt):
        if not isinstance(text, str) or not text.strip() or display(text) != text or not _static(text):
            raise ValueError("Provide reviewed plain text for both same-page prompts")
    slider = template["slider"]
    config = slider["Configuration"]
    maximum = config["CSSliderMax"]
    questions, settings, names = [], {}, {}
    for key, label in _labels(slider).items():
        name = names[key] = "amount_" + key
        questions.append(QuestionNumerical(question_name=name, question_text=f"{slider_prompt}\n{label}",
                                          min_value=0, max_value=maximum, max_decimal_places=0))
        settings[name] = dict(format=dict(type="slider", min=0, max=maximum, step=1,
                                          grid_intervals=config["GridLines"], show_value=True))
    options = _labels(template["confirmation"])
    questions.append(QuestionMultipleChoice(question_name="confirm", question_text=confirmation_prompt,
                                            question_options=list(options.values())))
    settings["confirm"] = dict(custom_validation=dict(select_exact_answer=options[inputs["accept_choice"]]))
    survey = Survey(questions)
    survey.add_question_group(questions[0].question_name, "confirm", "allocation")
    condition = IntegerTotal(operator="sum_not_equal", sources=list(names.values()), total=inputs["total"])
    survey.add_skip_rule("confirm", choice_skip_expression(condition, survey))
    schema = dict(questions=settings, survey=dict(presentation="group",
                  in_page_conditions={"confirm": condition.model_dump()}))
    validate_humanize_schema(survey, schema)
    return RestoredConfirmation(survey, schema, names)
