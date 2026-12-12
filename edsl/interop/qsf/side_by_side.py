"""Import one-column side-by-side tables that have a native matrix equivalent."""

import re

from ...questions import QuestionMatrix
from ...surveys.qsf_parser import QSFParser
from .choices import simple_order
from .questions import display, labels


def _static_axis(values, order):
    if not isinstance(values, dict) or not values:
        raise ValueError("Side-by-side row and answer definitions must be nonempty")
    ids = list(values) if order is None else [str(i) for i in order]
    if len(ids) != len(values) or set(ids) != set(values):
        raise ValueError("Side-by-side order does not cover each definition once")
    for definition in values.values():
        if not isinstance(definition, dict) or set(definition) != {"Display"}:
            raise ValueError("Customized side-by-side row or answer requires review")
    return ids


def _settings(raw):
    validation = raw.get("Validation") or {}
    if not isinstance(validation, dict) or validation.keys() - {"Settings"}:
        raise ValueError("Unrecognized side-by-side validation")
    settings = validation.get("Settings") or {}
    if (
        not isinstance(settings, dict)
        or settings.keys() - {"ForceResponse", "ForceResponseType", "Type"}
        or settings.get("Type") not in (None, "None")
        or settings.get("ForceResponse") not in (None, "ON", "OFF", "RequestResponse")
        or settings.get("ForceResponseType")
        not in (None, "ON", "OFF", "RequestResponse")
    ):
        raise ValueError("Custom side-by-side validation requires review")
    return settings


def single_column_matrix(q, raw, name, notes):
    columns = raw.get("AdditionalQuestions")
    if (
        raw.get("Selector") != "SBSMatrix"
        or not isinstance(columns, dict)
        or len(columns) != 1
        or str(raw.get("NumberOfQuestions")) != "1"
    ):
        raise ValueError(
            "Side-by-side layout requires a separate native response column for each source column"
        )
    ((column_id, column),) = columns.items()
    if (
        not isinstance(column, dict)
        or column.get("QuestionType") != "Matrix"
        or column.get("Selector") != "Likert"
        or column.get("SubSelector") not in ("SingleAnswer", "DL")
        or column.get("Choices") != raw.get("Choices")
        or column.get("QuestionID") != f"{q.id}#{column_id}"
    ):
        raise ValueError(
            "Side-by-side column has an unsupported response type or row binding"
        )

    parent_settings, child_settings = _settings(raw), _settings(column)
    for item in (raw, column):
        if any(
            item.get(k)
            for k in (
                "QuestionJS",
                "DynamicAnswers",
                "DynamicAnswersData",
                "DynamicChoices",
                "DynamicChoicesData",
                "DefaultChoices",
                "ChoiceDisplayLogic",
                "Language",
                "AnswerRandomization",
                "GradingData",
            )
        ):
            raise ValueError("Customized side-by-side behavior requires review")
    if any(
        column.get(k)
        for k in ("DisplayLogic", "SkipLogic", "InPageDisplayLogic", "Randomization")
    ):
        raise ValueError("Customized side-by-side column routing requires review")
    policy = raw.get("Randomization")
    shuffled = simple_order(policy, "All")
    if policy and not (shuffled or simple_order(policy, "None")):
        raise ValueError("Side-by-side row selection requires review")
    row_ids = _static_axis(raw["Choices"], raw.get("ChoiceOrder"))
    if (
        column.get("ChoiceOrder") is not None
        and _static_axis(column["Choices"], column["ChoiceOrder"]) != row_ids
    ):
        raise ValueError("Side-by-side column specifies a different row order")
    answers = column.get("Answers")
    order = _static_axis(answers, column.get("AnswerOrder"))
    recodes = column.get("RecodeValues") or {}
    if not isinstance(recodes, dict) or recodes.keys() - set(order):
        raise ValueError("Side-by-side answer recodes do not match the source scale")
    choices = QSFParser._normalize_choice_dict(answers, order, recodes, {})
    scale = labels(choices)
    rows = labels(q.choices)
    header = column.get("QuestionText") or ""
    source_text = " ".join(
        [
            header,
            *(v["Display"] for v in answers.values()),
            *(c.text for c in q.choices),
        ]
    )
    if (
        "${" in q.raw_text
        or any(t in source_text for t in ("${", "{{", "{%", "{#"))
        or re.search(
            r"<(?:img|iframe|video|audio|object|embed|script)\b",
            source_text + " " + q.raw_text,
            re.I,
        )
    ):
        raise ValueError("Dynamic or media-based side-by-side content requires review")
    prompt = "\n".join(filter(None, (display(q.raw_text), display(header))))
    if (
        parent_settings.get("ForceResponse") is not None
        and child_settings.get("ForceResponse") is not None
        and parent_settings["ForceResponse"] != child_settings["ForceResponse"]
    ):
        raise ValueError("Conflicting side-by-side response requirements need review")
    settings = {**parent_settings, **child_settings}
    request = (
        settings.get("ForceResponse") == "RequestResponse"
        or settings.get("ForceResponseType") == "RequestResponse"
    )
    if request:
        notes.append(
            "Review the original request-response reminder before fielding this matrix"
        )
    if column["SubSelector"] == "DL":
        notes.append("Dropdown matrix rendered as a single-choice grid")
    matrix = QuestionMatrix(
        question_name=name,
        question_text=prompt or "Rate each item.",
        question_items=rows,
        question_options=scale,
        randomize_items=shuffled,
        allow_partial=request or settings.get("ForceResponse") != "ON",
    )
    mapping = dict(
        column_id=column_id,
        qid=column["QuestionID"],
        export_tag=column.get("DataExportTag"),
        rows=dict(zip(row_ids, rows, strict=True)),
        choices=dict(zip(order, scale, strict=True)),
        recodes={c.id: c.recode if c.recode is not None else c.id for c in choices},
        row_export_tags=column.get("ChoiceDataExportTags")
        or raw.get("ChoiceDataExportTags")
        or {},
        variable_names=column.get("VariableNaming") or {},
        answer_export_tag=column.get("AnswerDataExportTag"),
    )
    return matrix, mapping
