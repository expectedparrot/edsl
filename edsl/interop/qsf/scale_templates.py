"""Restore a deleted scale whose source no longer supplies rows or response columns."""

from copy import deepcopy
from html import escape, unescape
import re


def _static(value):
    return not re.search(
        r"\$e?\{|\{[{%#]|<\s*(?:img|iframe|object|video|audio|script)\b",
        unescape(str(value)), re.I,
    )


def _captions(raw):
    """A single scale title or two endpoint labels. Never invent a missing response."""
    captions = raw.get("ColumnLabels") or []
    if not isinstance(captions, list) or any(not isinstance(c, dict) for c in captions):
        return None
    if not captions or all(c.get("IsLabelDefault") is True for c in captions):
        return []
    if len(captions) not in (1, 2) or any(
        c.keys() != {"Display", "IsLabelDefault"} or c["IsLabelDefault"] is not False
        or not isinstance(c["Display"], str) or not c["Display"].strip()
        or not _static(c["Display"]) or "<" in unescape(c["Display"])
        for c in captions
    ):
        return None
    return [c["Display"] for c in captions]


def shuffled_scale_inputs(raw):
    """Read a complete shuffle on the missing row axis of a deleted Likert grid."""
    if (raw.get("QuestionType") != "Matrix" or raw.get("Selector") != "Likert"
            or raw.get("SubSelector") != "SingleAnswer" or raw.get("Choices") not in ([], {})
            or raw.get("ChoiceOrder") != []):
        return None
    policy = raw.get("Randomization")
    if (
        not isinstance(policy, dict) or policy.get("Type") not in ("All", "Advanced")
        or policy.keys() - {"Type", "Advanced", "ConsistentScaleReversal", "EvenPresentation", "TotalRandSubset"}
        or policy.get("TotalRandSubset") not in (None, "")
        or any(policy.get(k) not in (None, False, "false") for k in ("EvenPresentation", "ConsistentScaleReversal"))
    ):
        return None
    layout = policy.get("Advanced")
    ids = []
    if policy["Type"] == "All":
        if layout is not None:
            return None
    else:
        if not isinstance(layout, dict) or layout.keys() - {
            "FixedOrder", "RandomizeAll", "RandomSubSet", "ScaleReversal", "TotalRandSubset", "Undisplayed"
        }:
            return None
        pool, slots = layout.get("RandomizeAll"), layout.get("FixedOrder")
        # The same all-random run can retain surplus placeholders after
        # deletion. Only the recorded IDs can be supplied on restoration.
        if (not isinstance(pool, list) or len(pool) < 2
                or not all(type(k) in (str, int) and re.fullmatch("[0-9]+", str(k)) for k in pool)
                or len(set(map(str, pool))) != len(pool)
                or not isinstance(slots, list) or len(slots) < len(pool)
                or any(slot != "{~Randomized~}" for slot in slots)
                or any(layout.get(k) for k in ("RandomSubSet", "ScaleReversal", "Undisplayed"))
                or layout.get("TotalRandSubset") not in (None, 0, "0", "")):
            return None
        ids = list(map(str, pool))
    columns = raw.get("AnswerRandomization")
    if columns and (
        not isinstance(columns, dict) or columns.get("Type") != "Advanced"
        or "Advanced" not in columns or columns["Advanced"] is not None
        or columns.keys() - {"Type", "Advanced", "TotalRandSubset", "ConsistentScaleReversal"}
        or columns.get("ConsistentScaleReversal") not in (None, True, False, "true", "false")
        or columns.get("TotalRandSubset") not in (None, "")
    ):
        return None
    tags = raw.get("ChoiceDataExportTags") or {}
    if not isinstance(tags, dict) or not all(
        isinstance(k, str) and isinstance(v, str) and _static(v) for k, v in tags.items()
    ):
        return None
    for key in ("RecodeValues", "VariableNaming"):
        values = raw.get(key) or {}
        if (not isinstance(values, dict) or not isinstance(raw.get("Answers"), dict)
                or any(k not in raw["Answers"] or str(v) != k for k, v in values.items())):
            return None
    return dict(row_ids=ids, column_order_required=bool(columns),
                unbound_export_tags=[k for k in tags if k not in ids])


def _supported(raw, *, columns=False):
    if (
        not isinstance(raw, dict) or not isinstance(raw.get("QuestionID"), str)
        or not raw["QuestionID"] or not isinstance(raw.get("QuestionText"), str)
    ):
        return False
    kind = raw.get("QuestionType")
    if kind == "Matrix" and _captions(raw) is None:
        return False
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
        kind != "Matrix"
        or (raw.get("Selector"), raw.get("SubSelector")) not in (
            ("Likert", "SingleAnswer"), ("Bipolar", None), ("Bipolar", "SingleAnswer"),
        )
        or not isinstance(raw.get("Answers"), dict) or not raw["Answers"]
        or not isinstance(raw.get("AnswerOrder"), list)
        or not all(isinstance(k, str) for k in raw["Answers"])
        or sorted(map(str, raw["AnswerOrder"])) != sorted(raw["Answers"])
        or not isinstance(raw.get("ColumnLabels") or [], list)
        or any(not isinstance(v, dict) or v.keys() != {"Display"} for v in raw["Answers"].values())
    ):
        return False
    allowed = {
        "QuestionID", "QuestionType", "Selector", "SubSelector", "QuestionText",
        "QuestionDescription", "QuestionText_Unsafe", "QuestionText_Safe",
        "DataExportTag", "DataVisibility", "Configuration", "Validation",
        "NextChoiceId", "NextAnswerId", "Answers", "AnswerOrder", "ColumnLabels", "Labels",
    }
    if raw.get("Selector") == "Bipolar":
        # The scale labels belong to columns. Both poles of each missing
        # statement must come from the caller, never from those labels.
        size = len(raw["AnswerOrder"])
        config = raw.get("Configuration") or {}
        if (
            not isinstance(config, dict) or config.keys() - {
                "QuestionDescriptionOption", "TextPosition", "ChoiceColumnWidth", "MobileFirst",
            }
            or raw.get("Labels") or not all(raw["Answers"])
            or size < 2 or _captions(raw) != [] or len(set(map(str, raw["AnswerOrder"]))) != size
            or str(raw.get("AnswerColumns", size)) != str(size)
            or any(not isinstance(v["Display"], str) or not v["Display"].strip()
                   for v in raw["Answers"].values())
        ):
            return False
        allowed.add("AnswerColumns")
    if shuffled_scale_inputs(raw):
        allowed.update(("Randomization", "AnswerRandomization", "VariableNaming",
                        "RecodeValues", "ChoiceDataExportTags"))
    if columns:
        allowed.discard("Labels")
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


def _unbound_profile(raw):
    """A complete deleted cell bank whose column IDs disagree with AnswerOrder."""
    if not isinstance(raw, dict) or (
        raw.get("QuestionType"), raw.get("Selector"), raw.get("SubSelector")
    ) != ("Matrix", "Profile", "SingleAnswer"):
        return False
    rows, cells = raw.get("Choices"), raw.get("Answers")
    order = raw.get("AnswerOrder")
    if (not isinstance(order, list) or len(order) < 2
            or not all(isinstance(k, (str, int)) and str(k).isdigit() for k in order)
            or len(set(map(str, order))) != len(order)
            or raw.get("AnswerColumns") != len(order)
            or not isinstance(rows, dict) or not rows or not isinstance(cells, dict)
            or cells.keys() != rows.keys() or not _static(cells)):
        return False
    expected = {str(i + 1) for i in range(len(order))}
    if expected == set(map(str, order)) or any(
        not isinstance(row, dict) or row.keys() != expected or any(
            not isinstance(cell, dict) or cell.keys() != {"Display"}
            or not isinstance(cell["Display"], str) or not cell["Display"].strip()
            for cell in row.values()
        ) for row in cells.values()
    ):
        return False
    # Reuse the deleted row-bank restrictions on metadata and dynamic behavior.
    return _supported(dict(raw, Selector="Likert", Answers=[], AnswerOrder=[], AnswerColumns=None),
                      columns=True)


def restore_profile_columns(template, cell_keys):
    """Map each exported column ID to a saved cell key before reusing a deleted profile."""
    if not _unbound_profile(template):
        raise ValueError("Expected an archived profile with conflicting column IDs")
    order = list(map(str, template["AnswerOrder"]))
    if (not isinstance(cell_keys, dict) or set(cell_keys) != set(order)
            or not all(isinstance(v, str) for v in cell_keys.values())
            or set(cell_keys.values()) != {str(i + 1) for i in range(len(order))}):
        raise ValueError("Bind each answer ID to a different saved cell key")
    payload = deepcopy(template)
    payload["Answers"] = {
        row: {key: cells[cell_keys[key]] for key in order}
        for row, cells in payload["Answers"].items()
    }
    result = _import_restored(payload)
    questions = result.survey.questions
    if len(questions) != 1 or questions[0].question_type != "matrix" or not questions[0].cell_labels:
        raise ValueError("Cannot restore the profile with these cell bindings")
    return result


def deleted_scale_template(raw, element):
    """Keep the scale and its original keys until a missing axis or binding is supplied."""
    if (
        element.raw == {"Type": "Question", "QuestionID": raw.get("QuestionID")}
        and (_supported(raw) or _supported(raw, columns=True) or _unbound_profile(raw))
    ):
        return deepcopy(raw)


def restore_scale_rows(template, rows, *, column_order=None):
    """Bind ordered source IDs to plain row labels and return a separate QSFImportResult.

    For bipolar scales, supply each pair in left:right order, e.g. Cold:Hot.
    A start position belongs only to the ID that originally carried it. Supplying
    labels never restores the question to the live survey or submits a response.
    If the shuffled grid lacks its column layout, supply the confirmed
    column_order ("fixed", "shuffle" or "random_direction") for this reuse.
    """
    if not _supported(template):
        raise ValueError("Expected an empty archived slider, Likert or bipolar scale")
    if template.get("Selector") == "Bipolar" and isinstance(rows, dict):
        for label in rows.values():
            if (not isinstance(label, str) or label.count(":") != 1
                    or not all(part.strip() for part in label.split(":"))):
                raise ValueError("Provide both endpoints as a left:right label for each bipolar row")
    inputs = shuffled_scale_inputs(template)
    if inputs and inputs["row_ids"] and (
        not isinstance(rows, dict) or set(rows) != set(inputs["row_ids"])
    ):
        raise ValueError("Supply exactly the row IDs in the archived shuffle pool")
    if inputs and inputs["column_order_required"]:
        modes = {"fixed": "None", "shuffle": "All", "random_direction": "ScaleReversal"}
        if not isinstance(column_order, str) or column_order not in modes:
            raise ValueError("Confirm column_order as fixed, shuffle or random_direction")
        policy = {"Type": modes[column_order]}
        if (column_order == "random_direction"
                and template["AnswerRandomization"].get("ConsistentScaleReversal") in (True, "true")):
            policy["ConsistentScaleReversal"] = True
        template = dict(template, AnswerRandomization=policy)
    elif column_order is not None:
        raise ValueError("Only a missing column layout can be supplied")
    result = _restore(template, rows, columns=False)
    if inputs:
        matrix, = result.survey.questions
        if (bool(matrix.randomize_items) != (len(rows) > 1)
                or any(d.feature in ("Randomization", "AnswerRandomization") for d in result.diagnostics)):
            raise ValueError("The supplied rows or columns could not retain the shuffle")
    return result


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
    if payload.get("Selector") == "Likert" and (captions := _captions(payload)):
        # Keep native answer keys untouched. Put the captions beside the
        # prompt, pairing endpoints with the actual displayed scale order.
        if len(captions) == 2:
            order = payload["AnswerOrder"]
            if len(order) < 2:
                raise ValueError("Two endpoint labels require two or more scale points")
            endpoints = [payload["Answers"][str(k)]["Display"] for k in (order[0], order[-1])]
            captions = [f"{point} — {caption}" for point, caption in zip(endpoints, captions)]
        payload["QuestionText"] += "<br>" + "<br>".join(captions)
        del payload["ColumnLabels"]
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
