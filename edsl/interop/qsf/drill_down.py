"""Map a Qualtrics DD answer tree onto selectable paths and per-level exports."""

from copy import deepcopy
from html import escape, unescape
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


def _levels(raw, notes=None):
    choices, order = raw.get("Choices"), raw.get("ChoiceOrder")
    if (
        raw.get("Selector") != "DL"
        or not isinstance(choices, dict)
        or not isinstance(order, list)
        or not order
        or sorted(map(str, order)) != sorted(choices)
    ):
        raise ValueError("Drill-down level order or answer tree is missing")
    if any(
        not isinstance(v, dict) or set(v) != {"Display"}
        for v in choices.values()
    ):
        raise ValueError("Drill-down choice has additional behavior")
    labels = [choices[str(k)]["Display"] for k in order]
    if len(labels) == 1 and isinstance(labels[0], str) and not unescape(labels[0]).strip():
        labels = [raw.get("QuestionText")]
        if notes is not None:
            notes.append("Used the question text for the sole blank menu label.")
    levels = [_label(label) for label in labels]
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
    tag = raw.get("DataExportTag")
    if not isinstance(tag, str) or not tag.strip():
        raise ValueError("Drill-down export tag is missing")
    text = raw.get("QuestionText")
    if not isinstance(text, str) or not display(text):
        raise ValueError("Drill-down question text is missing")
    return levels, order, optional, tag, text


def drill_down_test(test, qid, name, settings):
    """Match a submitted path at the level identified by a source answer ID."""
    match = re.fullmatch(r"q://([^/]+)/SelectableAnswer/([0-9]+)", test["ChoiceLocator"])
    if (
        not settings or not match or match[1] != qid
        or test.get("Operator") not in ("Selected", "NotSelected")
        or test.get("RightOperand") not in (None, "")
    ):
        return None
    codes = settings["format"]["source"]["codes"]
    path = next((label for label, code in codes.items() if code == match[2]), None)
    if path is None:
        return None
    # Include the separator so that East never matches Eastern. An optional
    # menu may stop at East itself. An absent submission proves neither test.
    prefix = path + " ~ "
    literal = repr(prefix).replace("{", r"\x7b").replace("}", r"\x7d")
    value = "{{ " + name + ".answer if " + name + " and " + name + ".answer else 'None' }}"
    op = "==" if test["Operator"] == "Selected" else "!="
    return f"({value} != None and ({value} + ' ~ ')[:{len(prefix)}] {op} {literal})"


def drill_down_question(raw, name, css, notes=None):
    levels, order, optional, tag, text = _levels(raw, notes)
    answers, tree = raw.get("Answers"), raw.get("AnswerMap")
    if not isinstance(tree, dict) or not tree:
        raise ValueError("Drill-down answer tree is missing")
    if isinstance(answers, list):
        answers = {str(i): answer for i, answer in enumerate(answers)}
    if not isinstance(answers, dict) or not answers:
        raise ValueError("Drill-down choices need source answer IDs")
    if any(not isinstance(v, dict) or set(v) != {"Display"} for v in answers.values()):
        raise ValueError("Drill-down choice has additional behavior")
    paths = {}
    seen = set()
    options = []

    def visit(branch, parent, depth):
        for code, children in branch.items():
            if code not in answers or code in seen:
                raise ValueError("Unknown or repeated drill-down answer ID")
            seen.add(code)
            path = _label(answers[code]["Display"])
            # A separately coded empty last cell must be selectable independently
            # of leaving the menu unanswered. Never guess between siblings.
            if (parent and path == parent + " ~ " and depth == len(levels)
                    and len(branch) == 1 and children is None):
                path += "(blank)"
                if notes is not None:
                    notes.append(f"Displayed empty terminal answer {code} as (blank).")
            if path.rpartition(" ~ ")[0] != parent or path.count(" ~ ") != depth - 1 or any(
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


def _template_levels(raw):
    allowed = {
        "QuestionID", "QuestionType", "Selector", "QuestionText", "DataExportTag",
        "QuestionDescription", "Configuration", "Choices", "ChoiceOrder", "Validation",
        "NextChoiceId", "NextAnswerId", "DataVisibility", "Language", "GradingData", "DefaultChoices",
    }
    if (
        not isinstance(raw, dict) or raw.keys() - allowed or raw.get("QuestionType") != "DD"
        or not isinstance(raw.get("QuestionID"), str) or not raw["QuestionID"]
    ):
        raise ValueError("Expected a deleted drill-down without answers or an answer map")
    _label(raw.get("QuestionText"))
    return _levels(raw)[0]


def deleted_drill_down_template(raw, element):
    """Keep an explicit trash placement only when the entire answer tree is absent."""
    if element.raw != {"Type": "Question", "QuestionID": raw.get("QuestionID")}:
        return None
    try:
        _template_levels(raw)
    except (TypeError, ValueError):
        return None
    return deepcopy(raw)


def restore_drill_down(template, paths):
    """Bind answer IDs to plain paths, parents first, and import as a separate survey."""
    from .scale_templates import _import_restored

    levels = _template_levels(template)
    if not isinstance(paths, dict) or not paths:
        raise ValueError("Provide source answer IDs and paths")
    answers, tree, nodes = {}, {}, {}
    for code, path in paths.items():
        if (not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_]+", code)
                or not isinstance(path, str) or path in nodes):
            raise ValueError("Provide distinct IDs and paths")
        parts = path.split(" ~ ")
        if len(parts) > len(levels) or any(not part.strip() for part in parts):
            raise ValueError("Each path needs a label at each supplied level")
        parent = " ~ ".join(parts[:-1])
        branch = tree
        if parent:
            if parent not in nodes:
                raise ValueError("Provide every parent before its children")
            container, parent_code = nodes[parent]
            if container[parent_code] is None:
                container[parent_code] = {}
            branch = container[parent_code]
        branch[code] = None
        nodes[path] = branch, code
        answers[code] = {"Display": escape(path)}
    payload = deepcopy(template)
    payload.update(Answers=answers, AnswerMap=tree)
    result = _import_restored(payload)
    if len(result.drill_down_settings) != 1:
        raise ValueError("Cannot restore drill-down with these paths")
    return result
