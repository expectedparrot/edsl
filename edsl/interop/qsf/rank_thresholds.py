"""Number boxes for alternatives ranked after a specified position."""

from copy import deepcopy
import re

from ...questions.exceptions import QuestionErrors
from ...surveys.exceptions import SurveyError
from .choices import _choice_group_source
from .matrix_entries import import_question_pair


def threshold_locator(raw):
    if (raw.get("QuestionType") != "RO" or raw.get("Selector") not in ("VR", "HR")
            or any(raw.get(k) for k in ("RecodeValues", "ChoiceDataExportTags", "VariableNaming",
                                        "DisplayLogic", "CarryForwardChoices"))):
        return None
    source = _choice_group_source(raw, r"ChoicesWithValuesGreaterThan\?v=[0-9]{0,5}", rank_boxes=True)
    if source:
        value = raw["DynamicChoices"]["Locator"].split("?v=")[1]
        return source, int(value) if value else None


def threshold_binding(compiler, raw, rows, guards, guard, page):
    locator = threshold_locator(raw)
    if not locator or locator[1] is None:
        return None
    source, cutoff = locator
    if (source not in rows or source in page or source not in guards or guards[source] != guard
            or compiler.question_placements[source] != 1 or compiler.scripted):
        return None
    parent, items = rows[source]
    origin = compiler.raw[source]
    if (len(items) != 1 or items[0].question_type != "rank"
            or not parent.validation or not parent.validation.force_response
            or origin.get("Selector") != "DND" or any(origin.get(k) for k in (
                "DisplayLogic", "SkipLogic", "InPageDisplayLogic", "DynamicChoices", "QuestionJS",
                "ChoiceDisplayLogic", "DefaultChoices", "Language", "ChoiceRandomization",
            ))):
        return None
    name = items[0].question_name
    rank = compiler.rankings.get(name)
    if (not rank or rank.choice_fields or rank.count != len(rank.choices) or cutoff > rank.count
            or not isinstance(origin.get("Choices"), dict)
            or set(rank.choices) != set(origin["Choices"])
            or not all(isinstance(opt, dict) and not opt.get("Image")
                       and isinstance(opt.get("Display"), str)
                       and not re.search(r"<|\$\{|\{[{%#]", opt["Display"])
                       for opt in origin["Choices"].values())
            or len(set(rank.choices.values())) != rank.count):
        return None
    return dict(source_id=source, rank_question=name, threshold=cutoff)


def restore_rank_threshold(template, *, threshold):
    """Bind a missing cutoff on a deleted follow-up. Rank 1 is the first position."""
    if (not isinstance(template, dict) or set(template) != {"source", "followup"}
            or not all(isinstance(v, dict) for v in template.values())):
        raise ValueError("Expected a saved ranking and follow-up")
    source, target = deepcopy(template["source"]), deepcopy(template["followup"])
    locator = threshold_locator(target)
    if (not locator or locator[1] is not None or locator[0] != source.get("QuestionID")
            or not target.get("QuestionID") or target["QuestionID"] == locator[0]
            or not isinstance(source.get("Choices"), dict)):
        raise ValueError("Expected a ranking and a matching blank threshold")
    if type(threshold) is not int or not 0 <= threshold <= len(source["Choices"]):
        raise ValueError("Supply a whole number from zero through the number of ranked options")
    target["DynamicChoices"]["Locator"] += str(threshold)
    pair = import_question_pair(source, target)
    if (not pair.humanize_schema or len(pair.questions) != 2
            or not pair.questions[-1].get("rank_threshold")
            or any(d.feature in {
                "DynamicChoices", "Randomization", "DisplayLogic", "QuestionJS", "SkipLogic",
                "InPageDisplayLogic", "PipedText", "Media", "DefaultChoices",
            } for d in pair.diagnostics)):
        raise ValueError("Could not bind the ranking and follow-up")
    return pair


def deleted_rank_threshold(compiler, raw, placement, discarded, locations):
    locator = threshold_locator(raw)
    if not locator or locator[1] is not None:
        return None
    source, target = locator[0], placement.question_id
    if any(qid not in discarded or len(locations[qid]) != 1 or qid in compiler.duplicate_qids
           or discarded[qid].raw.keys() - {"Type", "QuestionID"} for qid in (source, target)):
        return None
    payloads = {e["PrimaryAttribute"]: e["Payload"] for e in compiler.source_data["SurveyElements"]
                if e["Element"] == "SQ" and e.get("PrimaryAttribute") in (source, target)}
    if any(payloads.get(qid, {}).get("QuestionID") != qid for qid in (source, target)):
        return None
    template = dict(source=payloads[source], followup=payloads[target])
    try:
        # Check compilation only. The trial value never enters either survey.
        restore_rank_threshold(template, threshold=0)
    except (ValueError, TypeError, QuestionErrors, SurveyError):
        return None
    return deepcopy(template)
