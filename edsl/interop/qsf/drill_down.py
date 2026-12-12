"""Map a Qualtrics DD answer tree onto selectable paths and per-level exports."""

from html import unescape
import re

from ...questions import QuestionMultipleChoice
from .prompt_content import styled_prompt
from .questions import display


def _label(text):
    if not isinstance(text, str) or re.search(r"<[a-zA-Z/!]|\$\{|\{[{%#]", text):
        raise ValueError("Drill-down labels require literal text")
    value = unescape(text)
    if any(mark in value for mark in ("{{", "{%", "{#", "${")):
        raise ValueError("Dynamic drill-down label requires review")
    if not value.strip():
        raise ValueError("Empty drill-down label")
    return value


def drill_down_question(raw, name, css):
    choices, order = raw.get("Choices"), raw.get("ChoiceOrder")
    answers, tree = raw.get("Answers"), raw.get("AnswerMap")
    if (
        raw.get("Selector") != "DL"
        or not isinstance(choices, dict)
        or not isinstance(order, list)
        or not order
        or sorted(map(str, order)) != sorted(choices)
        or not isinstance(tree, dict)
        or not tree
    ):
        raise ValueError("Drill-down level order or answer tree is missing")
    if isinstance(answers, list):
        answers = {str(i): answer for i, answer in enumerate(answers)}
    if not isinstance(answers, dict) or not answers:
        raise ValueError("Drill-down choices need source answer IDs")
    if any(
        not isinstance(v, dict) or set(v) != {"Display"}
        for v in (*choices.values(), *answers.values())
    ):
        raise ValueError("Drill-down choice has additional behavior")
    levels = [_label(choices[str(k)]["Display"]) for k in order]
    config = raw.get("Configuration") or {}
    if (
        not isinstance(config, dict)
        or config.keys() - {"VariableCount", "QuestionDescriptionOption"}
        or any(
            raw.get(k)
            for k in (
                "QuestionJS",
                "Language",
                "DefaultChoices",
                "DynamicChoices",
                "DynamicChoicesData",
                "ChoiceDisplayLogic",
                "RecodeValues",
                "VariableNaming",
                "AnswerRandomization",
                "GradingData",
            )
        )
        or raw.get("Randomization") not in (None, {}, {"Type": "None"})
        or not isinstance(raw.get("DataVisibility") or {}, dict)
        or any((raw.get("DataVisibility") or {}).values())
    ):
        raise ValueError("Drill-down choices or presentation require review")
    validation = raw.get("Validation") or {}
    if not isinstance(validation, dict):
        raise ValueError("Invalid drill-down validation")
    settings = validation.get("Settings", {})
    if (
        not isinstance(settings, dict)
        or validation.keys() - {"Settings"}
        or settings.keys() - {"Type", "ForceResponse", "ForceResponseType"}
        or settings.get("Type") not in (None, "None")
        or settings.get("ForceResponse", "OFF") not in ("ON", "OFF", "RequestResponse")
        or settings.get("ForceResponseType") not in (None, "ON", "OFF", "RequestResponse")
    ):
        raise ValueError("Drill-down validation requires review")
    optional = settings.get("ForceResponse") != "ON" or settings.get("ForceResponseType") == "RequestResponse"
    paths = {}
    seen = set()
    options = []

    def visit(branch, parent, depth):
        for code, children in branch.items():
            if code not in answers or code in seen:
                raise ValueError("Unknown or repeated drill-down answer ID")
            seen.add(code)
            path = _label(answers[code]["Display"])
            if path.rpartition(" ~ ")[0] != parent or any(
                not part.strip() for part in path.split(" ~ ")
            ):
                raise ValueError("Drill-down label does not match its parent")
            if depth <= len(levels):
                if path in paths:
                    raise ValueError("Duplicate drill-down path")
                paths[path] = code
                if optional or children is None or depth == len(levels):
                    options.append(path)
            if children is not None:
                if not isinstance(children, dict) or not children:
                    raise ValueError("Invalid drill-down branch")
                visit(children, path, depth + 1)

    visit(tree, "", 1)
    if (
        seen != answers.keys()
        or not options
        or max(len(p.split(" ~ ")) for p in paths) < len(levels)
    ):
        raise ValueError("Drill-down levels do not match the available answers")
    tag = raw.get("DataExportTag")
    if not isinstance(tag, str) or not tag.strip():
        raise ValueError("Drill-down export tag is missing")
    text = raw.get("QuestionText")
    if not isinstance(text, str) or not display(text):
        raise ValueError("Drill-down question text is missing")
    presentation = {
        "optional": optional,
        "format": {
            "type": "drill_down",
            "levels": levels,
            "source": {"columns": [f"{tag}_{key}" for key in order], "codes": paths},
        },
    }
    if "<" in text:
        nodes, rules = styled_prompt(text, name)
        presentation["prompt_content"] = nodes
        css[name] = rules
    prompt = display(text)
    question = QuestionMultipleChoice(
        question_name=name, question_text=prompt, question_options=options
    )
    question.question_presentation = (
        "{{ question_text }}\n"
        + " ~ ".join(levels)
        + "\n{% for option in question_options %}{{ option }}\n{% endfor %}"
        + "Only one option may be selected."
    )
    return question, presentation
