"""Restore a deleted scale whose source no longer supplies rows or response columns."""

from copy import deepcopy
from html import escape, unescape
import re


def _static(value):
    return not re.search(
        r"\$e?\{|\{[{%#]|<\s*(?:img|iframe|object|video|audio|script)\b",
        unescape(str(value)), re.I,
    )


def _supported(raw, *, columns=False):
    if (
        not isinstance(raw, dict) or not isinstance(raw.get("QuestionID"), str)
        or not raw["QuestionID"] or not isinstance(raw.get("QuestionText"), str)
    ):
        return False
    kind = raw.get("QuestionType")
    if columns:
        choices = raw.get("Choices")
        shuffle = raw.get("Randomization")
        if (
            kind != "Matrix" or raw.get("Selector") != "Likert"
            or raw.get("SubSelector") not in ("SingleAnswer", "DL")
            or raw.get("Answers") not in ([], {}) or raw.get("AnswerOrder") != []
            or not isinstance(choices, dict) or not choices
            or not isinstance(raw.get("ChoiceOrder"), list)
            or not all(isinstance(k, str) and k for k in choices)
            or sorted(map(str, raw["ChoiceOrder"])) != sorted(choices)
            or any(
                not isinstance(v, dict) or v.keys() - {"Display", "ExclusiveAnswer"}
                or v.get("ExclusiveAnswer") or not isinstance(v.get("Display"), str)
                or not v["Display"].strip() or not _static(v["Display"])
                for v in choices.values()
            )
            or (shuffle and (
                not isinstance(shuffle, dict) or shuffle.get("Type") != "All"
                or shuffle.keys() - {"Type", "Advanced", "TotalRandSubset"}
                or shuffle.get("Advanced") or shuffle.get("TotalRandSubset")
            ))
        ):
            return False
    elif kind == "Slider" and raw.get("Selector") == "HSLIDER":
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
    if columns:
        allowed -= {"ColumnLabels", "Labels"}
        allowed.update(("Choices", "ChoiceOrder", "Randomization"))
    elif raw.get("Choices") not in ([], {}) or raw.get("ChoiceOrder") != []:
        return False
    validation = raw.get("Validation") or {}
    visibility = raw.get("DataVisibility") or {}
    if not isinstance(validation, dict) or validation.keys() - {"Settings"}:
        return False
    settings = validation.get("Settings", {})
    return (
        not any(value for k, value in raw.items() if k not in allowed)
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
        and (_supported(raw) or _supported(raw, columns=True))
    ):
        return deepcopy(raw)


def restore_scale_rows(template, rows):
    """Bind ordered source IDs to plain row labels and return a separate QSFImportResult.

    A start position belongs only to the ID that originally carried it. Supplying
    labels never restores the question to the live survey or submits a response.
    """
    if not _supported(template):
        raise ValueError("Expected an empty archived slider or Likert scale")
    return _restore(template, rows, columns=False)


def restore_scale_columns(template, columns):
    """Bind ordered response IDs and plain labels to a deleted Likert grid."""
    if not _supported(template, columns=True):
        raise ValueError("Expected an archived Likert matrix with no answer columns")
    return _restore(template, columns, columns=True)


def _restore_question(template, bindings, axis):
    """Reimport a copy with author-supplied IDs in their declared order."""
    columns = axis == "column"
    if not isinstance(bindings, dict) or not bindings or any(
        not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_]+", key)
        or not isinstance(label, str) or not label.strip() or not _static(label)
        for key, label in bindings.items()
    ):
        raise ValueError(f"Provide {axis} IDs and nonempty static labels")
    if len(set(bindings.values())) != len(bindings):
        raise ValueError(f"{axis.title()} labels must be distinct")
    payload = deepcopy(template)
    payload["Answers" if columns else "Choices"] = {k: {"Display": escape(v)} for k, v in bindings.items()}
    payload["AnswerOrder" if columns else "ChoiceOrder"] = list(bindings)
    return _import_restored(payload)


def _import_restored(payload, *, graphics=None):
    """Build an independent one-question block without changing the live survey."""
    from .importer import import_qsf

    qid = payload["QuestionID"]
    block = {
        "ID": "BL_scale", "Type": "Standard", "Description": "Restored question",
        "BlockElements": [{"Type": "Question", "QuestionID": qid}],
    }
    return import_qsf({
        "SurveyEntry": {},
        "SurveyElements": [
            {"Element": "SQ", "PrimaryAttribute": qid, "Payload": payload},
            {"Element": "BL", "Payload": [block]},
            {"Element": "FL", "Payload": {
                "Type": "Root", "Flow": [{"Type": "Block", "ID": block["ID"]}],
            }},
        ],
    }, graphics=graphics)


def _restore(template, bindings, *, columns):
    result = _restore_question(template, bindings, "column" if columns else "row")
    items = result.survey.questions
    if template["QuestionType"] == "Slider":
        settings = (result.humanize_schema or {}).get("questions", {})
        if len(items) != len(bindings) or any(
            settings.get(item.question_name, {}).get("format", {}).get("type") != "slider"
            for item in items
        ):
            raise ValueError("Cannot restore the archived slider settings for these bindings")
    elif len(items) != 1 or items[0].question_type != "matrix" or (
        len(items[0].question_items) != (len(template["Choices"]) if columns else len(bindings))
        or (columns and items[0].question_options != list(bindings.values()))
    ):
        raise ValueError("Cannot restore the archived matrix for these labels")
    return result
