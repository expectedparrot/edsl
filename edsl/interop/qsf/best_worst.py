"""Forced MaxDiff tasks use exactly one distinct row for each endpoint."""

import re

from ...questions import QuestionMatrix
from .choices import simple_order
from .prompt_content import styled_prompt
from .questions import display


# Some authors widen a column with a line of tiny white underscores.
# Never discard ordinary underscores or other text in a styled span.
_SPACER = re.compile(
    r'<span style="color:#ffffff;">\s*<span style="font-size:1px;">'
    r'_{20,}</span>\s*</span>\s*$', re.I,
)
_EDITOR = re.compile(
    r'<span class="GingerNoCheck(?:Start|End)"></span>|'
    r'<span class="GINGER_SOFATWARE_correct"(?: (?:grcontextid|ginger_sofatware_\w+)="[-\w?:]+")*>',
    re.I,
)


def _axis(raw, order, definitions, name):
    ids, cells = raw.get(order), raw.get(definitions)
    if not isinstance(ids, list) or not isinstance(cells, dict):
        raise ValueError("Expected fixed, ordered MaxDiff rows and columns")
    keys = list(map(str, ids))
    if len(keys) != len(cells) or set(keys) != set(cells):
        raise ValueError("MaxDiff order must list each ID once")
    labels = {}
    for key in keys:
        entry = cells[key]
        if (
            not re.fullmatch(r"[1-9][0-9]*", key) or not isinstance(entry, dict)
            or entry.keys() != {"Display", "ExclusiveAnswer"}
            or entry["ExclusiveAnswer"] is not True or not isinstance(entry["Display"], str)
        ):
            raise ValueError("MaxDiff needs exclusive, static cells")
        text = _SPACER.sub("", entry["Display"])
        styled_prompt(text, name)
        label = " ".join(display(text).split())
        if not label or any(mark in label for mark in ("${", "$e{", "{{", "{%", "{#")):
            raise ValueError("MaxDiff needs literal labels")
        labels[key] = label
    if len(set(labels.values())) != len(labels):
        raise ValueError("MaxDiff labels must be distinguishable")
    return labels


def best_worst(raw, name):
    settings = raw.get("Validation")
    policy = raw.get("Randomization")
    if (
        not isinstance(settings, dict) or settings.keys() != {"Settings"}
        or settings["Settings"] not in (
            {"ForceResponse": "ON", "Type": "None"},
            {"ForceResponse": "ON", "ForceResponseType": "ON", "Type": "None"},
        )
        or (policy and not any(simple_order(policy, k) for k in ("All", "None")))
        or any(raw.get(k) for k in (
            "SubSelector", "DefaultChoices", "DynamicChoices", "DynamicChoicesData",
            "DynamicAnswers", "DynamicAnswersData", "ChoiceDisplayLogic", "AnswerDisplayLogic",
            "ChoiceGroups", "ChoiceRandomization", "AnswerRandomization", "RecodeValues",
            "QuestionJS", "GradingData", "Language", "CarryForwardChoices",
        ))
    ):
        raise ValueError("MaxDiff order or validation requires review")
    rows = _axis(raw, "ChoiceOrder", "Choices", name)
    columns = _axis(raw, "AnswerOrder", "Answers", name)
    tags = raw.get("ChoiceDataExportTags") or {}
    if (
        len(columns) != 2 or len(rows) < 2
        or not isinstance(tags, dict) or not tags.keys() <= rows.keys()
        or any(not isinstance(tag, str) or not tag.strip() for tag in tags.values())
        or len(set(tags.values())) != len(tags)
    ):
        raise ValueError("MaxDiff needs two endpoints and unambiguous row tags")
    text = raw.get("QuestionText")
    if not isinstance(text, str) or not display(text) or any(
        raw.get(k) and display(raw[k]) != display(text)
        for k in ("QuestionText_Safe", "QuestionText_Unsafe")
    ):
        raise ValueError("MaxDiff requires one static prompt")
    text = _EDITOR.sub(lambda m: "" if m[0].endswith("</span>") else "<span>", text)
    content, css = styled_prompt(text, name)
    for i, key in enumerate(columns):
        colors = set(re.findall(r"(?<![-\w])color:\s*(#[0-9a-fA-F]{6})\s*;", raw["Answers"][key]["Display"]))
        if len(colors) == 1:
            css += (f'\n.edsl-survey-item[data-question-name="{name}"] '
                    f'.edsl-matrix-endpoint-{i} {{ color: {colors.pop()}; }}')
    keys = {cid: "row_" + cid for cid in rows}
    item = QuestionMatrix(
        question_name=name, question_text=display(text),
        question_items=list(keys.values()), item_labels={keys[k]: v for k, v in rows.items()},
        question_options=list(columns.values()), randomize_items=simple_order(policy, "All"),
        unique_columns=True, require_all_columns=True, allow_partial=True,
    )
    binding = dict(
        kind="best_worst", source_id=raw["QuestionID"], target=name, rows=keys,
        columns=columns, export_tags=tags, randomize_items=item.randomize_items,
    )
    return item, binding, content, css
