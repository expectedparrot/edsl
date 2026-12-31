"""Keep broken choice references in Trash out of live response paths."""

from copy import deepcopy
import re

from .logic import boolean_expression


def copy_inputs(child):
    """Find the choice source and the exact option IDs tested for exposure."""
    dynamic = child.get("DynamicChoices")
    if (not isinstance(dynamic, dict) or dynamic.get("DynamicType") != "ChoiceGroup"
            or dynamic.get("Type") != "Dynamic"
            or dynamic.keys() - {"DynamicType", "Type", "Locator", "Description"}
            or child.get("QuestionType") != "MC" or child.get("Selector") != "SAVR"
            or child.get("SubSelector") != "TX"
            or any(child.get(k) for k in (
                "Choices", "ChoiceOrder", "Randomization", "DefaultChoices", "ChoiceDisplayLogic",
                "DynamicChoicesData", "QuestionJS", "SkipLogic", "InPageDisplayLogic", "Language",
                "RecodeValues", "DynamicAnswers", "DynamicAnswersData", "ChoiceDataExportTags",
            ))):
        return None
    match = re.fullmatch(r"q://([^/{}]+)/ChoiceGroup/AllChoices\?displayLogic=0", str(dynamic.get("Locator")))
    if not match:
        return None
    required = {match[1]: []}

    def displayed(term):
        qid = term.get("QuestionID")
        loc = re.fullmatch(r"q://([^/{}]+)/SelectableChoice/([0-9]+)", str(term.get("ChoiceLocator")))
        if (not loc or qid != loc[1] or qid == match[1] or term.get("QuestionIDFromLocator") != qid
                or term.get("Type") != "Expression" or term.get("LogicType") != "Question"
                or term.get("Operator") not in ("Displayed", "NotDisplayed")
                or term.get("LeftOperand") != f"q://{qid}/ChoiceDisplayed/{loc[2]}"
                or term.get("QuestionIsInLoop") not in (None, "no") or term.get("RightOperand")):
            return None
        ids = required.setdefault(qid, [])
        if loc[2] not in ids:
            ids.append(loc[2])
        return "True"

    logic = child.get("DisplayLogic")
    if (logic and not boolean_expression(logic, displayed)) or child.get("QuestionID") in required:
        return None
    return required


def deleted_choice_copy(compiler, raw, discarded, locations):
    """Only preserve missing banks, not unsupported banks with authored options."""
    inputs = copy_inputs(raw)
    if not inputs or not raw.get("QuestionID"):
        return None
    qid = raw["QuestionID"]
    ids = [*inputs, qid]
    if any(k not in discarded or len(locations[k]) != 1 or compiler.question_placements[k]
           or k in compiler.duplicate_qids or discarded[k].raw.keys() - {"Type", "QuestionID"}
           for k in ids):
        return None
    payloads = {e["PrimaryAttribute"]: e["Payload"] for e in compiler.source_data["SurveyElements"]
                if e["Element"] == "SQ" and e.get("PrimaryAttribute") in ids}
    if any(payloads.get(k, {}).get("QuestionID") != k for k in ids):
        return None
    source = payloads[next(iter(inputs))]
    if (source.get("QuestionType") not in ("Timing", "DB") or source.get("DynamicChoices")
            or copy_inputs(payloads[qid]) != inputs):
        return None
    for key, options in inputs.items():
        other = payloads[key]
        if options and other.get("QuestionType") != "DB" and not (
            other.get("QuestionType") == "MC" and not other.get("DynamicChoices")
            and isinstance(other.get("Choices"), dict) and set(options).isdisjoint(other["Choices"])
        ):
            return None
    return deepcopy(dict(followup=payloads[qid], references={k: payloads[k] for k in inputs}))


def restore_choice_copy(template, *, questions):
    """Restore a standalone copy using confirmed source and display-controller SQ payloads."""
    from .importer import import_qsf

    if not isinstance(template, dict) or not isinstance(template.get("followup"), dict):
        raise ValueError("Expected a deleted choice copy")
    child = deepcopy(template["followup"])
    inputs = copy_inputs(child)
    if (not inputs or not isinstance(questions, dict) or questions.keys() != inputs.keys()
            or not isinstance(template.get("references"), dict) or template["references"].keys() != inputs.keys()):
        raise ValueError("Supply exactly the referenced multiple-choice questions")
    elements, steps = [], []
    for qid, ids in inputs.items():
        item = questions[qid]
        if (not isinstance(item, dict) or item.get("QuestionID") != qid
                or item.get("QuestionType") != "MC" or not isinstance(item.get("Choices"), dict)
                or not item["Choices"] or not set(ids) <= item["Choices"].keys()
                or not isinstance(item.get("ChoiceOrder"), list)
                or sorted(map(str, item["ChoiceOrder"])) != sorted(item["Choices"])
                or any(item.get(k) for k in ("DynamicChoices", "QuestionJS", "SkipLogic", "Language"))):
            raise ValueError(f"Supply the original multiple-choice definition and tested IDs for {qid}")
        elements.append(dict(Element="SQ", PrimaryAttribute=qid, Payload=deepcopy(item)))
        steps.extend([dict(Type="Question", QuestionID=qid), dict(Type="Page Break")])
    elements.append(dict(Element="SQ", PrimaryAttribute=child["QuestionID"], Payload=child))
    steps.append(dict(Type="Question", QuestionID=child["QuestionID"]))
    elements.append(dict(Element="BL", Payload=[dict(ID="BL_copy", Type="Standard", BlockElements=steps)]))
    elements.append(dict(Element="FL", Payload=dict(Type="Root", Flow=[dict(Type="Block", ID="BL_copy")])))
    result = import_qsf(dict(SurveyEntry={}, SurveyElements=elements))
    if (not result.humanize_schema or [r["qid"] for r in result.questions] != [*inputs, child["QuestionID"]]
            or any(len(r["edsl_names"]) != 1 for r in result.questions)
            or result.questions[-1].get("copied_choices", {}).get("source_id") != next(iter(inputs))
            or any(d.feature in {
                "DynamicChoices", "Randomization", "DisplayLogic", "QuestionJS", "SkipLogic",
                "InPageDisplayLogic", "PipedText", "Media", "DefaultChoices", "ChoiceDisplayLogic",
            } for d in result.diagnostics)):
        raise ValueError("The supplied questions do not restore the copy and its display conditions")
    return result
