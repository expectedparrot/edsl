"""Restore deleted Likert follow-ups with a missing axis and a carry-forward link."""

from copy import deepcopy
from dataclasses import dataclass
import re

from ...surveys.in_page_conditions import literal
from .questions import display
from .scale_templates import _import_restored, _static


_ROW_PIPE = re.compile(r"\$\{q://(QID\d+)/ChoiceGroup/SelectedAnswers/([1-9]\d*)\}")
_MISSING = "q://undefined/ChoiceGroup/undefined"


def _bank(mapping, *, unique=False):
    if (not isinstance(mapping, dict) or len(mapping) < 2
            or any(not isinstance(k, str) or not re.fullmatch(r"x?[1-9]\d*", k)
                   or not isinstance(v, str) or not v.strip() or not _static(v) or display(v) != v
                   for k, v in mapping.items())
            or (unique and len(set(mapping.values())) != len(mapping))):
        raise ValueError("Supply ordered source IDs with plain text labels")
    return mapping


def _axis(raw, axis, *, pipes=False):
    order = list(map(str, raw["ChoiceOrder" if axis == "Choices" else "AnswerOrder"]))
    entries = raw[axis]
    if (not isinstance(entries, dict) or sorted(order) != sorted(entries)
            or any(not k.isdigit() or set(v) != {"Display"} or not isinstance(v["Display"], str)
                   for k, v in entries.items())):
        raise ValueError("Expected complete ordered matrix labels")
    labels = {k: display(entries[k]["Display"]) for k in order}
    if pipes:
        _bank({k: _ROW_PIPE.sub("value", v) for k, v in labels.items()})
        return labels
    return _bank(labels, unique=True)


def _kind(raw):
    allowed = {
        "QuestionID", "DataExportTag", "QuestionType", "Selector", "SubSelector", "QuestionText",
        "QuestionDescription", "Choices", "ChoiceOrder", "Answers", "AnswerOrder", "Configuration",
        "Randomization", "RecodeValues", "ChoiceDataExportTags", "NextChoiceId", "NextAnswerId",
        "Validation", "DataVisibility", "DynamicChoices", "DynamicAnswers",
    }
    shuffle = raw["Randomization"]
    settings = raw["Validation"]["Settings"]
    if (raw.get("QuestionType") != "Matrix" or raw["Selector"] != "Likert"
            or raw["SubSelector"] != "SingleAnswer" or not re.fullmatch(r"QID\d+", raw["QuestionID"])
            or any(v for k, v in raw.items() if k not in allowed)
            or any((raw.get("DataVisibility") or {}).values())
            or not _static(raw["QuestionText"]) or not display(raw["QuestionText"])
            or (raw.get("Configuration") or {}).keys() - {
                "QuestionDescriptionOption", "TextPosition", "ChoiceColumnWidth", "RepeatHeaders",
                "WhiteSpace", "MobileFirst",
            }
            or set(raw["Validation"]) != {"Settings"} or settings["Type"] != "None"
            or settings.get("ForceResponse") != "OFF"
            or settings.keys() - {"Type", "ForceResponse", "ForceResponseType"}
            or shuffle.get("Type") != "All" or shuffle.get("Advanced") is not None
            or shuffle.get("TotalRandSubset") not in ("", None)
            or shuffle.keys() - {"Type", "Advanced", "TotalRandSubset"}):
        raise ValueError("Expected an optional shuffled Likert grid")
    tags = raw.get("ChoiceDataExportTags") or {}
    codes = raw["RecodeValues"]
    if (not isinstance(tags, dict) or not isinstance(codes, dict) or not codes
            or any(not isinstance(tag, str) or not tag for tag in tags.values())
            or any(not re.fullmatch(r"x?[1-9]\d*", key) or not re.fullmatch(r"-?\d+", str(value))
                   for key, value in codes.items())):
        raise ValueError("Invalid matrix export metadata")
    if raw["Choices"] in ([], {}) and raw["ChoiceOrder"] == []:
        fixed = _axis(raw, "Answers")
        if raw.get("DynamicChoices") == dict(Type="Dynamic", DynamicType="ChoiceGroup", Locator=_MISSING):
            if not raw.get("DynamicAnswers") and set(codes) == set(fixed) and tags and all(
                re.fullmatch(r"x[1-9]\d*", k) for k in tags
            ):
                return "missing_row_source", None
        dynamic = raw.get("DynamicAnswers") or {}
        match = re.fullmatch(r"q://(QID\d+)/ChoiceGroup/SelectedAnswers", dynamic.get("Locator", ""))
        if (match and not raw.get("DynamicChoices") and not tags and dynamic.get("Type") == "Dynamic"
                and dynamic.get("DynamicType") == "ChoiceGroup"
                and not dynamic.keys() - {"Type", "DynamicType", "Locator", "Description"}):
            return "selected_columns", match[1]
    elif (raw["Answers"] in ([], {}) and raw["AnswerOrder"] == []
          and not raw.get("DynamicChoices") and not raw.get("DynamicAnswers")):
        rows = _axis(raw, "Choices", pipes=True)
        found = {qid for text in rows.values() for qid, _ in _ROW_PIPE.findall(text)}
        if len(found) == 1 and not tags.keys() - rows.keys():
            return "piped_rows", found.pop()
    raise ValueError("Unsupported missing matrix axis")


def carry_inputs(template):
    """List required bindings without inferring a link from similar labels."""
    child = template["followup"]
    mode, qid = _kind(child)
    if mode == "missing_row_source":
        if template.get("source") is not None:
            raise ValueError("An undefined row source must be supplied separately")
        return dict(mode=mode, locator=_MISSING, row_ids=list(child["ChoiceDataExportTags"]))
    source = template["source"]
    if (source["QuestionID"] != qid or qid == child["QuestionID"]
            or source["QuestionType"] != "Matrix" or source["Selector"] != "Likert"
            or source["SubSelector"] != "SingleAnswer"):
        raise ValueError("Expected the referenced source matrix")
    rows = _axis(source, "Choices")
    options = _axis(source, "Answers")
    if mode == "selected_columns":
        ids = list(_axis(child, "Answers")) + ["x" + key for key in options]
        if set(ids) != set(child["RecodeValues"]):
            raise ValueError("Recode keys must cover both column banks")
        return dict(mode=mode, source_id=qid, column_ids=ids)
    for text in _axis(child, "Choices", pipes=True).values():
        if any(key not in rows for _, key in _ROW_PIPE.findall(text)):
            raise ValueError("Piped statement is absent from the source matrix")
    return dict(mode=mode, source_id=qid, column_ids=list(child["RecodeValues"]))


def deleted_matrix_carry(compiler, raw, placement):
    if (not raw.get("Randomization") or raw.get("Selector") != "Likert"
            or placement.raw != {"Type": "Question", "QuestionID": raw.get("QuestionID")}
            or compiler.scripted):
        return None
    try:
        _, qid = _kind(raw)
        if qid and (qid in compiler.duplicate_qids or compiler.question_placements[qid] != 1):
            return None
        template = dict(source=compiler.raw.get(qid), followup=raw)
        carry_inputs(template)
        return deepcopy(template)
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


@dataclass
class RestoredMatrixCarry:
    survey: object
    humanize_schema: dict
    row_keys: dict[str, str]
    column_keys: dict[str, str]
    recodes: dict[str, str]


def restore_matrix_carry(template, *, displayed_rows_from=None, rows=None, column_order=None, columns=None):
    """Build an independent two-page survey from a deleted matrix and reviewed bindings."""
    from edsl import QuestionMatrix, Survey
    from edsl.coop.coop_humanize_schema import validate_humanize_schema

    inputs = carry_inputs(template)
    mode = inputs["mode"]
    child = template["followup"]
    if mode == "missing_row_source":
        if not isinstance(displayed_rows_from, dict) or any(v is not None for v in (rows, column_order, columns)):
            raise ValueError("Supply a confirmed matrix definition to carry all displayed rows")
        source = displayed_rows_from
    else:
        if displayed_rows_from is not None:
            raise ValueError("Cannot replace a known source")
        source = template["source"]
    if (source.get("QuestionID") == child["QuestionID"] or source.get("QuestionType") != "Matrix"
            or source.get("Selector") != "Likert" or source.get("SubSelector") != "SingleAnswer"
            or any(source.get(k) for k in ("QuestionJS", "DisplayLogic", "InPageDisplayLogic", "SkipLogic",
                                         "Language", "DynamicChoices", "DynamicAnswers", "ChoiceDisplayLogic"))):
        raise ValueError("Expected an independent source matrix")
    original = _import_restored(deepcopy(source))
    if original.diagnostics or not original.humanize_schema or len(original.survey.questions) != 1:
        raise ValueError("Source matrix needs review")
    first, = original.survey.questions
    statements, points = _axis(source, "Choices"), _axis(source, "Answers")
    if (first.question_type != "matrix" or first.question_items != list(statements.values())
            or first.question_options != list(points.values())):
        raise ValueError("Expected fixed membership and unambiguous labels on the source matrix")
    name = first.question_name
    answer = f"({name}.answer or {{}})"
    if mode == "missing_row_source":
        labels = {"x" + k: v for k, v in statements.items()}
        if set(labels) != set(inputs["row_ids"]):
            raise ValueError("Row source does not match the exported row tags")
        headings = _axis(child, "Answers")
    elif mode == "selected_columns":
        labels = _bank(rows)
        if columns is not None or not isinstance(column_order, list) or sorted(column_order) != sorted(inputs["column_ids"]):
            raise ValueError("Order every fixed and carried column exactly once")
        bank = {**_axis(child, "Answers"), **{"x" + k: v for k, v in points.items()}}
        headings = {key: bank[key] for key in column_order}
    else:
        if rows is not None or column_order is not None or set(_bank(columns)) != set(inputs["column_ids"]):
            raise ValueError("Supply labels in order for every recorded column ID")
        headings = columns
        def inject(match):
            return "{{ " + answer + ".get(" + literal(statements[match[2]]) + ", '') }}"
        labels = {key: _ROW_PIPE.sub(inject, text) for key, text in _axis(child, "Choices", pipes=True).items()}

    row_keys = {key: "row_" + key for key in labels}
    column_keys = {key: "column_" + key for key in headings}
    options = list(column_keys.values())
    if mode == "selected_columns":
        terms = []
        for key, code in column_keys.items():
            term = repr([code])
            if key.startswith("x"):
                term = f"({term} if {literal(headings[key])} in {answer}.values() else [])"
            terms.append(term)
        options = "{{ " + " + ".join(terms) + " }}"
    second = QuestionMatrix(
        question_name="followup" if name != "followup" else "followup_2",
        question_text=display(child["QuestionText"]), question_items=list(row_keys.values()),
        item_labels={row_keys[k]: text for k, text in labels.items()},
        question_options=options, column_labels={column_keys[k]: text for k, text in headings.items()},
        allow_partial=True, randomize_items=True,
    )
    survey = Survey([first, second])
    survey.add_question_group(name, name, "source_page")
    survey.add_question_group(second.question_name, second.question_name, "followup_page")
    schema = deepcopy(original.humanize_schema)
    schema["questions"][second.question_name] = {"optional": True}
    validate_humanize_schema(survey, schema)
    return RestoredMatrixCarry(survey, schema, row_keys, column_keys,
                               {column_keys[k]: v for k, v in child["RecodeValues"].items()})
