"""Preserve deleted follow-ups whose shuffle still names retired matrix rows."""

from copy import deepcopy
import re

from ...questions.exceptions import QuestionErrors
from ...surveys.exceptions import SurveyError
from .matrix_entries import import_question_pair, matrix_complement_source, unselected_slots


def row_changes(template):
    """Return two inventories without inferring how the author would pair them."""
    if (not isinstance(template, dict) or set(template) != {"source", "followup"}
            or not all(isinstance(v, dict) for v in template.values())):
        raise ValueError("Expected a saved matrix and checkbox template")
    parent, child = template["source"], template["followup"]
    source = matrix_complement_source(child)
    rows = parent.get("Choices")
    slots = unselected_slots(child.get("Randomization"))
    if (
        not source or source != parent.get("QuestionID") or not child.get("QuestionID")
        or source == child["QuestionID"] or not slots
        or parent.get("QuestionType") != "Matrix" or parent.get("Selector") != "Likert"
        or parent.get("SubSelector") not in ("SingleAnswer", "MultipleAnswer")
        or not isinstance(rows, dict) or not all(re.fullmatch("[0-9]+", k) for k in rows)
        or not isinstance(parent.get("ChoiceOrder"), list)
        or sorted(map(str, parent["ChoiceOrder"])) != sorted(rows)
        or any(parent.get(k) for k in (
            "QuestionJS", "DisplayLogic", "InPageDisplayLogic", "SkipLogic", "Language",
            "DynamicChoices", "DynamicAnswers", "ChoiceDisplayLogic",
        ))
    ):
        raise ValueError("Expected a matrix with a static row inventory and a shuffled follow-up")
    ids = {key[1:] for key in slots[0]}
    retired, unassigned = sorted(ids - rows.keys()), sorted(rows.keys() - ids)
    if not retired or len(retired) != len(unassigned):
        raise ValueError("Expected one unassigned row per retired slot")
    return dict(retired=retired, unassigned=unassigned)


def deleted_matrix_followup(compiler, raw, placement):
    source = matrix_complement_source(raw)
    if (not source or placement.raw.keys() - {"Type", "QuestionID"}
            or compiler.question_placements[source] != 1 or source in compiler.duplicate_qids):
        return None
    payloads = {e["PrimaryAttribute"]: e["Payload"] for e in compiler.source_data["SurveyElements"]
                if e["Element"] == "SQ" and e.get("PrimaryAttribute") in (source, placement.question_id)}
    template = dict(source=payloads.get(source), followup=payloads.get(placement.question_id))
    if (not template["followup"] or template["followup"].get("QuestionID") != placement.question_id
            or not template["source"] or template["source"].get("QuestionID") != source):
        return None
    try:
        changes = row_changes(template)
        # Only test compilation. Never store the trial binding in either survey.
        restore_matrix_followup(template, row_map=dict(zip(changes["retired"], changes["unassigned"])))
    except (ValueError, TypeError, QuestionErrors, SurveyError):
        return None
    return deepcopy(template)


def restore_matrix_followup(template, *, row_map):
    """Return a standalone matrix and checkbox with explicitly reassigned slots.

    Map every retired row ID to a different unassigned matrix row ID. Use
    strings without the optional Qualtrics x prefix, e.g. {"4": "18"}.
    """
    changes = row_changes(template)
    if (not isinstance(row_map, dict) or set(row_map) != set(changes["retired"])
            or not all(isinstance(v, str) for v in row_map.values())
            or sorted(row_map.values()) != changes["unassigned"]):
        raise ValueError("Map each retired row to one distinct unassigned row ID")
    source, child = deepcopy(template["source"]), deepcopy(template["followup"])
    layout = child["Randomization"]["Advanced"]
    for part in ("RandomizeAll", "FixedOrder"):
        for i, slot in enumerate(layout[part]):
            key = str(slot).removeprefix("x")
            if key in row_map:
                layout[part][i] = ("x" if str(slot).startswith("x") else "") + row_map[key]
    result = import_question_pair(source, child)
    if (not result.humanize_schema or len(result.questions) != 2
            or not result.questions[-1].get("unselected_matrix_rows")
            or any(d.feature in {
                "DynamicChoices", "Randomization", "DisplayLogic", "QuestionJS", "SkipLogic",
                "InPageDisplayLogic", "PipedText", "Media", "DefaultChoices", "MatrixTextEntry",
            } for d in result.diagnostics)):
        raise ValueError("Cannot restore the matrix and dependent checkbox")
    return result
