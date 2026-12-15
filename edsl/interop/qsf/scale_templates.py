"""Restore a deleted scale whose source no longer supplies any row definitions."""

from copy import deepcopy
from html import escape, unescape
import re


def _static(value):
    return not re.search(
        r"\$e?\{|\{[{%#]|<\s*(?:img|iframe|object|video|audio|script)\b",
        unescape(str(value)), re.I,
    )


def _supported(raw):
    if (
        not isinstance(raw, dict) or not isinstance(raw.get("QuestionID"), str)
        or not raw["QuestionID"] or not isinstance(raw.get("QuestionText"), str)
    ):
        return False
    kind = raw.get("QuestionType")
    if kind == "Slider" and raw.get("Selector") == "HSLIDER":
        config = raw.get("Configuration")
        if not isinstance(config, dict) or not {"CSSliderMin", "CSSliderMax"} <= config.keys():
            return False
    elif (
        kind != "Matrix" or raw.get("Selector") != "Likert"
        or raw.get("SubSelector") != "SingleAnswer"
        or not isinstance(raw.get("Answers"), dict) or not raw["Answers"]
        or not isinstance(raw.get("AnswerOrder"), list)
        or not all(isinstance(k, str) for k in raw["Answers"])
        or sorted(map(str, raw["AnswerOrder"])) != sorted(raw["Answers"])
        or not isinstance(raw.get("ColumnLabels") or [], list)
        or any(not isinstance(v, dict) or v.keys() != {"Display"} for v in raw["Answers"].values())
        or any(not isinstance(c, dict) or not c.get("IsLabelDefault") for c in raw.get("ColumnLabels") or [])
    ):
        return False
    allowed = {
        "QuestionID", "QuestionType", "Selector", "SubSelector", "QuestionText",
        "QuestionDescription", "QuestionText_Unsafe", "QuestionText_Safe",
        "DataExportTag", "DataVisibility", "Configuration", "Validation",
        "NextChoiceId", "NextAnswerId", "Answers", "AnswerOrder", "ColumnLabels", "Labels",
    }
    validation = raw.get("Validation") or {}
    visibility = raw.get("DataVisibility") or {}
    if not isinstance(validation, dict) or validation.keys() - {"Settings"}:
        return False
    settings = validation.get("Settings", {})
    return (
        raw.get("Choices") in ([], {}) and raw.get("ChoiceOrder") == []
        and not any(value for k, value in raw.items() if k not in allowed)
        and isinstance(visibility, dict) and not any(visibility.values())
        and isinstance(settings, dict)
        and not settings.keys() - {"ForceResponse", "ForceResponseType", "Type"}
        and settings.get("Type") in (None, "None")
        and settings.get("ForceResponse") in (None, "OFF", "ON", "RequestResponse")
        and all(_static(raw.get(k)) for k in ("QuestionText", "Answers", "Labels"))
    )


def deleted_scale_template(raw, element):
    """Keep the scale and any ID-specific thumb positions, without inferring rows."""
    if (
        element.raw == {"Type": "Question", "QuestionID": raw.get("QuestionID")}
        and _supported(raw)
    ):
        return deepcopy(raw)


def restore_scale_rows(template, rows):
    """Bind ordered source IDs to plain row labels and return a separate QSFImportResult.

    A start position belongs only to the ID that originally carried it. Supplying
    labels never restores the question to the live survey or submits a response.
    """
    from .importer import import_qsf

    if not _supported(template):
        raise ValueError("Expected an empty archived slider or Likert scale")
    if not isinstance(rows, dict) or not rows or any(
        not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_]+", key)
        or not isinstance(label, str) or not label.strip() or not _static(label)
        for key, label in rows.items()
    ):
        raise ValueError("Provide row IDs and nonempty static labels")
    if len(set(rows.values())) != len(rows):
        raise ValueError("Row labels must be distinct")
    qid = template["QuestionID"]
    payload = dict(
        deepcopy(template), Choices={k: {"Display": escape(v)} for k, v in rows.items()},
        ChoiceOrder=list(rows),
    )
    block = {
        "ID": "BL_scale", "Type": "Standard", "Description": "Restored scale",
        "BlockElements": [{"Type": "Question", "QuestionID": qid}],
    }
    result = import_qsf({
        "SurveyEntry": {},
        "SurveyElements": [
            {"Element": "SQ", "PrimaryAttribute": qid, "Payload": payload},
            {"Element": "BL", "Payload": [block]},
            {"Element": "FL", "Payload": {
                "Type": "Root", "Flow": [{"Type": "Block", "ID": block["ID"]}],
            }},
        ],
    })
    items = result.survey.questions
    if template["QuestionType"] == "Slider":
        settings = (result.humanize_schema or {}).get("questions", {})
        if len(items) != len(rows) or any(
            settings.get(item.question_name, {}).get("format", {}).get("type") != "slider"
            for item in items
        ):
            raise ValueError("Cannot restore the archived slider settings for these rows")
    elif len(items) != 1 or items[0].question_type != "matrix" or len(items[0].question_items) != len(rows):
        raise ValueError("Cannot restore the archived matrix for these rows")
    return result
