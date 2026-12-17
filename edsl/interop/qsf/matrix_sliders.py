"""Rebind deleted slider follow-ups after an author changes a matrix scale."""

from copy import deepcopy
import re

from ...questions.exceptions import QuestionErrors
from ...surveys.exceptions import SurveyError


def matrix_slider_locator(raw):
    dynamic = raw.get("DynamicChoices")
    if (raw.get("QuestionType") != "Slider" or raw.get("Selector") != "HSLIDER"
            or not isinstance(dynamic, dict) or set(dynamic) != {"Type", "DynamicType", "Locator"}
            or dynamic.get("Type") != "Dynamic" or dynamic.get("DynamicType") != "ChoiceGroup"):
        return None
    return re.fullmatch(
        r"q://([^/{}]+)/ChoiceGroup/(?:Unselected|Selected)ChoicesForAnswer/([0-9]+)",
        str(dynamic["Locator"]),
    )


def deleted_matrix_sliders(compiler, raw, placement):
    """Keep the full two definitions, with no guess at a missing scale point."""
    match = matrix_slider_locator(raw)
    if not match or placement.raw.keys() - {"Type", "QuestionID"}:
        return None
    source, missing = match.groups()
    # Keep editor flags as exported, even those ignored for runtime ordering.
    payloads = {
        e["Payload"].get("QuestionID", e.get("PrimaryAttribute")): e["Payload"]
        for e in compiler.source_data["SurveyElements"] if e["Element"] == "SQ"
    }
    parent = payloads.get(source, {})
    raw = payloads.get(placement.question_id, {})
    answers = parent.get("Answers")
    ids = parent.get("AnswerOrder")
    if (
        compiler.question_placements[source] != 1 or source in compiler.duplicate_qids
        or not matrix_slider_locator(raw) or raw.get("Choices") or raw.get("ChoiceOrder")
        or raw.get("Randomization") or raw.get("DynamicChoicesData")
        or not isinstance(parent.get("Choices"), dict) or not parent["Choices"]
        or not isinstance(parent.get("ChoiceOrder"), list)
        or sorted(map(str, parent["ChoiceOrder"])) != sorted(parent["Choices"])
        or parent.get("QuestionID") != source or raw.get("QuestionID") != placement.question_id
        or parent.get("QuestionType") != "Matrix" or parent.get("Selector") != "Likert"
        or parent.get("SubSelector") != "SingleAnswer"
        or not isinstance(answers, dict) or not isinstance(ids, list) or len(ids) < 2
        or missing in answers or sorted(map(str, ids)) != sorted(answers)
        or any(not re.fullmatch("[0-9]+", key) for key in answers)
        or any(z.get(k) for z in (parent, raw) for k in (
            "QuestionJS", "DisplayLogic", "InPageDisplayLogic", "SkipLogic", "Language",
        ))
    ):
        return None
    # Check that the pair actually compiles. The test binding is discarded
    # and must never be stored as the author's choice.
    template = {"source": parent, "followup": raw}
    try:
        restore_matrix_sliders(template, answer_id=str(ids[0]))
    except (ValueError, TypeError, QuestionErrors, SurveyError):
        return None
    return deepcopy(template)


def restore_matrix_sliders(template, *, answer_id):
    """Choose a surviving answer ID explicitly and return a separate runnable pair."""
    from .importer import import_qsf

    if (not isinstance(template, dict) or set(template) != {"source", "followup"}
            or not all(isinstance(v, dict) for v in template.values())):
        raise ValueError("Expected a saved matrix and slider template")
    source, target = deepcopy(template["source"]), deepcopy(template["followup"])
    match = matrix_slider_locator(target)
    qid = target.get("QuestionID")
    if (
        not match or not isinstance(qid, str) or not qid or qid == match[1]
        or source.get("QuestionID") != match[1]
        or not isinstance(answer_id, str) or not re.fullmatch("[0-9]+", answer_id)
        or not isinstance(source.get("Answers"), dict) or match[2] in source["Answers"]
        or answer_id not in source["Answers"] or not isinstance(source.get("AnswerOrder"), list)
        or sorted(map(str, source["AnswerOrder"])) != sorted(source["Answers"])
    ):
        raise ValueError("Supply an existing answer ID from the source matrix")
    target["DynamicChoices"]["Locator"] = match[0][:match.start(2)] + answer_id
    block = {
        "Type": "Standard", "ID": "BL_restored",
        "BlockElements": [
            {"Type": "Question", "QuestionID": match[1]},
            {"Type": "Page Break"},
            {"Type": "Question", "QuestionID": qid},
        ],
    }
    result = import_qsf({
        "SurveyEntry": {},
        "SurveyElements": [
            {"Element": "SQ", "PrimaryAttribute": match[1], "Payload": source},
            {"Element": "SQ", "PrimaryAttribute": qid, "Payload": target},
            {"Element": "BL", "Payload": [block]},
            {"Element": "FL", "Payload": {"Type": "Root", "Flow": [
                {"Type": "Block", "ID": block["ID"]},
            ]}},
        ],
    })
    if (
        not result.humanize_schema or len(result.questions) != 2
        or result.questions[-1].get("carried_matrix_rows", {}).get("answer_id") != answer_id
        or len(result.slider_settings) != len(source.get("Choices") or {})
        or any(d.feature in {
            "DynamicChoices", "Randomization", "DisplayLogic", "QuestionJS", "SkipLogic",
            "InPageDisplayLogic", "PipedText", "Media", "Slider", "DefaultChoices",
        } for d in result.diagnostics)
    ):
        raise ValueError("Cannot restore the matrix and dependent slider rows")
    return result
