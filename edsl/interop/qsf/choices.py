"""Qualtrics choice definitions and response identities."""

from collections import Counter
from dataclasses import dataclass, replace
from itertools import groupby
import re

from .randomization import position_list


def all_choice_bank(question, raw, questions, definitions, *, slider=False, label_only=False, slider_group=None):
    """Resolve an explicit unfiltered copy in definition order, never respondent order."""
    from .questions import display

    dynamic = raw.get("DynamicChoices")
    if (
        not isinstance(dynamic, dict)
        or dynamic.keys() - {"Type", "DynamicType", "Locator", "Description"}
        or dynamic.get("Type") != "Dynamic" or dynamic.get("DynamicType") != "ChoiceGroup"
        or any(raw.get(k) for k in (
            "Choices", "ChoiceOrder", "ChoiceDisplayLogic", "DynamicChoicesData",
            "DynamicAnswers", "DynamicAnswersData", "DefaultChoices", "ChoiceGroups",
        ))
        or (raw.get("Randomization") and not any(
            simple_order(raw["Randomization"], kind) for kind in ("All", "None")
        ))
    ):
        return None
    group = re.escape(slider_group) if slider_group else r"AllChoices\?displayLogic=0"
    match = re.fullmatch(r"q://([^/{}]+)/ChoiceGroup/" + group, str(dynamic.get("Locator")))
    if not match or match[1] == question.id or match[1] not in questions:
        return None
    parent = definitions.get(match[1], {})
    cells = parent.get("Choices")
    choices = questions[match[1]].choices
    ids = [c.id for c in choices]
    if (
        parent.get("QuestionType") not in (("Slider", "MC") if slider else ("MC", "RO"))
        or parent.get("DynamicChoices") or parent.get("Language")
        or not cells or not isinstance(cells, dict)
        or not isinstance(parent.get("ChoiceOrder"), list)
        or ids != list(map(str, parent["ChoiceOrder"]))
        or len(ids) != len(set(ids)) or set(ids) != set(cells)
        or any(
            not isinstance(c, dict) or "Display" not in c
            or c.keys() - ({"Display", "TextEntry"} if label_only else {"Display"})
            for c in cells.values()
        )
        or any(
            not isinstance(c.text, str) or not display(c.text)
            or re.search(r"<(?:img|iframe|script|audio|video|object)\b", c.text, re.I)
            for c in choices
        )
    ):
        return None
    return match[1], choices


def copied_choices(question, raw, questions, definitions):
    """Materialize a static label bank with the target's own IDs and codes."""
    matrix = question.type == "matrix_single" and raw.get("Selector") == "Likert"
    form = raw.get("QuestionType") == "TE" and raw.get("Selector") == "FORM"
    if not (matrix or form or question.type in ("single_choice", "multi_choice")):
        return None
    bank = all_choice_bank(question, raw, questions, definitions, label_only=matrix or form)
    if not bank or any(raw.get(k) for k in ("ChoiceDataExportTags", "Language", "CarryForwardChoices")):
        return None
    source, choices = bank
    codes = {} if matrix else raw.get("RecodeValues") or {}
    if (
        not isinstance(codes, dict) or codes.keys() - {"x" + c.id for c in choices}
        or any(not re.fullmatch(r"[0-9]+", c.id) or re.search(r"\$e?\{|\{[{%#]", c.text) for c in choices)
    ):
        return None
    # AllChoices (unlike AllChoicesTextEntry) uses the authored label
    # even if the original choice also has a text input.
    copied = [replace(
        c, id="x" + c.id, export_tag=None,
        recode=str(codes["x" + c.id]) if "x" + c.id in codes else None,
    ) for c in choices]
    local = dict(raw, DynamicChoices=None, Choices={c.id: {"Display": c.text} for c in copied},
                 ChoiceOrder=[c.id for c in copied])
    return source, replace(question, choices=copied), local


def choice_definitions(raw):
    values = raw.get("Choices") or {}
    return (
        {str(i): c for i, c in enumerate(values)}
        if isinstance(values, list)
        else values
    )


def flagged(value):
    return str(value).lower() in ("true", "on", "1", "yes")


def _row_policy(policy):
    """Ignore explicitly disabled presentation switches."""
    if not isinstance(policy, dict):
        return policy
    return {
        key: value
        for key, value in policy.items()
        if key not in {"ConsistentScaleReversal", "EvenPresentation"}
        or value not in (None, False, "false")
    }


def effective_choice_order(raw, key):
    """Remove retained switches only when their associated draw is inactive."""
    policy = raw.get(key)
    if (
        isinstance(policy, dict) and policy.get("Type") == "None"
        and (
            raw.get("QuestionType") in ("MC", "Matrix", "SBS", "RO")
            # For slider rows require explicit empty layout and sample
            # settings. Never infer the direction of the scale itself.
            or (raw.get("QuestionType") == "Slider" and key == "Randomization"
                and "Advanced" in policy and policy.get("TotalRandSubset") == ""
                and policy.get("EvenPresentation") in (None, False, "false"))
        )
        and policy.get("Advanced") is None and policy.get("TotalRandSubset") in (None, "")
        and all(policy.get(k) in (None, True, False, "true", "false")
                for k in ("EvenPresentation", "ConsistentScaleReversal"))
    ):
        # No subset or scale exists for these switches to act on.
        return {k: v for k, v in policy.items() if k not in ("EvenPresentation", "ConsistentScaleReversal")}
    # A full SBS row shuffle has no scale reversal or selection quota.
    # Do not infer an order from a partial or balanced layout.
    if (
        raw.get("QuestionType") == "SBS" and key == "Randomization"
        and isinstance(policy, dict) and policy.get("Type") == "All"
        and policy.get("Advanced") is None
        and policy.get("ConsistentScaleReversal") in (None, True, False, "true", "false")
    ):
        return _row_policy({k: v for k, v in policy.items() if k != "ConsistentScaleReversal"})
    if (
        not isinstance(policy, dict)
        or not (
            raw.get("QuestionType") in ("Matrix", "MC")
            or (raw.get("QuestionType") == "Slider" and key == "Randomization"
                and policy.get("Type") == "Advanced")
        )
        or policy.get("ConsistentScaleReversal") not in (True, "true")
    ):
        return policy
    kind, layout = policy.get("Type"), policy.get("Advanced")
    # Qualtrics can retain the checkbox after switching the ordering mode.
    # For advanced layouts require an explicitly empty reversal pool. Slot,
    # subset and even-presentation checks still apply to the remaining policy.
    if (
        (kind in ("All", "None") and layout is None)
        or (kind == "Advanced" and isinstance(layout, dict) and layout.get("ScaleReversal") == [])
    ):
        return {k: v for k, v in policy.items() if k != "ConsistentScaleReversal"}
    return policy


def simple_order(policy, kind):
    """The QSF editor can retain an explicit no-op or full-order policy."""
    if kind == "None":
        policy = _row_policy(policy)
    return (
        isinstance(policy, dict)
        and policy.get("Type") == kind
        and not policy.keys() - {"Type", "Advanced", "TotalRandSubset"}
        and (policy.get("Advanced") is None or (kind == "None" and policy.get("Advanced") == ""))
        and policy.get("TotalRandSubset") in (None, "")
    )


def collapse_adjacent_choice_ids(data):
    """Compile runs of a single radio ID once when the response bank is complete."""
    from .questions import display

    elements = data["SurveyElements"]
    questions = [(i, e) for i, e in enumerate(elements) if e.get("Element") == "SQ"]
    counts = Counter(e["Payload"].get("QuestionID", e.get("PrimaryAttribute")) for _, e in questions)
    recovered = {}
    for index, element in questions:
        raw = element["Payload"]
        qid = raw.get("QuestionID", element.get("PrimaryAttribute"))
        order = raw.get("ChoiceOrder")
        if (
            not isinstance(qid, str) or counts[qid] != 1
            or element.get("PrimaryAttribute", qid) != qid
            or raw.get("QuestionType") != "MC" or raw.get("Selector") not in ("SAHR", "SAVR", "SACOL", "DL")
            or not isinstance(order, list) or not all(type(k) in (str, int) and str(k) for k in order)
        ):
            continue
        keys = list(map(str, order))
        unique = [key for key, _ in groupby(keys)]
        if len(unique) == len(keys) or len(unique) < 2 or len(set(unique)) != len(unique):
            continue
        choices = raw.get("Choices")
        codes = raw.get("RecodeValues")
        groups = raw.get("ChoiceGroups", {})
        if (
            not isinstance(choices, dict) or not isinstance(codes, dict)
            or set(unique) != choices.keys() or codes.keys() != choices.keys()
            or any(type(c) not in (str, int) or not str(c).strip() for c in codes.values())
            or len(set(map(str, codes.values()))) != len(codes)
            or any(not isinstance(cell, dict) or set(cell) != {"Display"}
                   or not isinstance(cell["Display"], str) or not display(cell["Display"]).strip()
                   for cell in choices.values())
            or any(raw.get(k) for k in ("DynamicChoices", "DynamicChoicesData", "ChoiceDisplayLogic",
                                        "ChoiceRandomization", "AnswerRandomization", "DefaultChoices"))
            or (raw.get("Randomization") and not simple_order(effective_choice_order(raw, "Randomization"), "None"))
            or not isinstance(groups, dict)
            or any(not isinstance(g, dict) or g.get("Options") != [] for g in groups.values())
        ):
            continue
        if not recovered:
            elements = list(elements)
        elements[index] = dict(element, Payload=dict(raw, ChoiceOrder=unique))
        recovered[qid] = dict(source_order=keys, choice_ids=unique, recode_values={k: str(codes[k]) for k in unique})
    return (dict(data, SurveyElements=elements) if recovered else data), recovered


def inactive_essay_orders(source, questions, placements):
    """Identify old form rows on a single essay referenced as one answer."""
    candidates = set()
    for qid, raw in questions.items():
        choices = raw.get("Choices")
        order = raw.get("ChoiceOrder")
        if (
            raw.get("QuestionType") == "TE" and raw.get("Selector") == "ESTB"
            and raw.get("Randomization") == "All" and placements[qid] == 1
            and isinstance(choices, dict) and choices and isinstance(order, list)
            and len(order) == len(choices) and set(map(str, order)) == choices.keys()
            and all(
                isinstance(row, dict) and row.get("TextEntry") == "on"
                and row.get("TextEntryLength") == "Essay"
                and not row.keys() - {"TextEntry", "TextEntryLength", "TextEntryValidation", "Display"}
                for row in choices.values()
            )
            and not any(raw.get(k) for k in (
                "DynamicChoices", "DynamicChoicesData", "ChoiceDisplayLogic", "DynamicAnswers",
                "DynamicAnswersData", "Answers", "AnswerOrder", "DefaultChoices",
            ))
        ):
            candidates.add(qid)
    if not candidates:
        return []
    # A live prompt must read the unqualified value. Any reference to a
    # particular row, including one from a rule, makes this ambiguous.
    direct, other = set(), set()
    references = [source.flow.raw, *(block.raw for block in source.blocks)]
    for qid, raw in questions.items():
        if placements[qid]:
            direct.update(re.findall(
                r"\$\{q://([^/{}]+)/ChoiceTextEntryValue\}", str(raw.get("QuestionText", ""))
            ))
            references.append(raw)
    while references:
        value = references.pop()
        if isinstance(value, dict):
            references.extend(v for k, v in value.items() if k != "QuestionText_Unsafe")
        elif isinstance(value, list):
            references.extend(value)
        elif isinstance(value, str):
            other.update(re.findall(r"q://([^/{}\s]+)/(?!ChoiceTextEntryValue(?:\}|$))", value))
    return sorted((candidates & direct) - other)


def inactive_choice_order(raw):
    """Recognize editor remnants without dropping real draws or hidden rows."""
    policy = raw.get("Randomization")
    if raw.get("QuestionType") == "DB" and policy in ("ScaleReversal", "Advanced"):
        # A passive passage has no slots to reorder. Still check the source
        # inventories and dynamic writers below.
        policy = {"Type": "All"}
    if (
        raw.get("QuestionType") in ("DB", "TE")
        and policy in ("All", "None")
    ):
        # Older exports spell the no-op as a string. Apply the same checks
        # for row definitions, ordering and dynamic sources as for an object.
        policy = {"Type": "All"}
    if policy == {"TotalRandSubset": ""}:
        return True
    if not simple_order(_row_policy(policy), "All"):
        return False
    if any(raw.get(key) for key in (
        "DynamicChoices", "DynamicChoicesData", "DynamicAnswers",
        "DynamicAnswersData", "ChoiceDisplayLogic", "Answers", "AnswerOrder",
    )):
        return False
    kind, selector = raw.get("QuestionType"), raw.get("Selector")
    choices = raw.get("Choices") or {}
    order = raw.get("ChoiceOrder") or []
    if (kind == "Slider" and selector in ("HSLIDER", "HBAR")) or (
        kind == "TE" and selector == "FORM"
    ):
        return (
            isinstance(choices, dict) and len(choices) == 1
            and (not order or (
                isinstance(order, list) and len(order) == 1 and str(order[0]) in choices
            ))
        )
    return not choices and not order and (
        # The static-passage checks still require an optional, visible
        # stem with no response slots, logic-supplied choices or scripts.
        (kind == "MC" and raw.get("Choices") in ([], {}) and selector in (
            "SAVR", "SAHR", "SACOL", "MAVR", "MAHR", "MACOL"
        ))
        or (kind == "DB" and selector == "TB")
        or (kind == "TE" and selector in ("SL", "ML", "ESTB"))
    )


def carousel_matrix_settings(raw):
    """Use a single shared scale with one statement on screen at a time."""
    config = raw.get("Configuration") or {}
    if (
        not isinstance(config, dict)
        or config.keys() - {"QuestionDescriptionOption", "TextPosition", "ChoiceColumnWidth",
                            "ChoiceColumnWidthPixels", "MobileFirst", "RepeatHeaders",
                            "ShowProgress", "AutoadvanceStatements"}
        or config.get("TextPosition", "inline") != "inline"
        or any(not isinstance(config.get(k, True), bool) for k in ("ShowProgress", "AutoadvanceStatements"))
        or any(raw.get(k) for k in ("DefaultChoices", "DynamicChoices", "DynamicChoicesData",
                                    "DynamicAnswers", "DynamicAnswersData", "ChoiceDisplayLogic",
                                    "AnswerDisplayLogic", "ColumnLabels"))
        or any(not isinstance(raw.get(k), dict) or not raw[k] or any(
            not isinstance(c, dict) or c.get("DisplayLogic") or flagged(c.get("TextEntry"))
            or c.get("Image") or not isinstance(c.get("Display"), str)
            for c in raw[k].values()
        ) for k in ("Choices", "Answers"))
    ):
        raise ValueError("Unsupported carousel matrix configuration")
    return {"format": {"type": "carousel", "advance_on_select": config.get("AutoadvanceStatements", True)}}


def drag_drop_matrix_settings(raw):
    """One statement per card, one destination per scale point."""
    config = raw.get("Configuration") or {}
    if (
        not isinstance(config, dict)
        or config.keys()
        - {
            "QuestionDescriptionOption",
            "NumColumns",
            "Stack",
            "ChoiceColumnWidth",
            "MobileFirst",
        }
        or str(config.get("NumColumns", 1)) not in ("1", "2", "3", "4")
        or (
            config.get("Stack") not in (None, "ON", "OFF")
            and not isinstance(config.get("Stack"), bool)
        )
        or raw.get("DefaultChoices")
        or any(
            raw.get(key)
            for key in (
                "DynamicChoices",
                "DynamicChoicesData",
                "DynamicAnswers",
                "DynamicAnswersData",
                "ChoiceDisplayLogic",
            )
        )
        or any(
            not isinstance(choice, dict)
            or flagged(choice.get("TextEntry"))
            or choice.get("DisplayLogic")
            for choice in choice_definitions(raw).values()
        )
    ):
        raise ValueError("Unsupported drag-and-drop matrix configuration")
    return {
        "format": {
            "type": "drag_drop",
            "columns": int(config.get("NumColumns", 1)),
            "stack": config.get("Stack") in ("ON", True),
        }
    }


def matrix_column_order(q, raw):
    """A static scale can draw columns independently from its rows."""
    scale = _row_policy(raw.get("AnswerRandomization"))
    if (raw.get("QuestionType") == "Matrix" and raw.get("Selector") == "Profile"
            and raw.get("SubSelector") == "MultipleAnswer" and q.type == "matrix_multi"
            and simple_order(scale, "All") and len(q.scale) >= 2):
        # profile_checkboxes validates the nested bank before enabling either shuffle.
        return "All"
    if (
        raw.get("QuestionType") != "Matrix" or raw.get("Selector") != "Likert"
        or raw.get("SubSelector") != "SingleAnswer" or q.type != "matrix_single"
        or not isinstance(scale, dict) or scale.get("Type") not in ("All", "ScaleReversal")
        or scale.get("ConsistentScaleReversal") not in (None, True, "true")
        or not simple_order({k: v for k, v in scale.items() if k != "ConsistentScaleReversal"}, scale["Type"])
        or any(raw.get(k) for k in ("DynamicAnswers", "DynamicAnswersData", "AnswerDisplayLogic"))
        or len(q.scale) < 2 or not isinstance(raw.get("Answers"), dict)
        or set(raw["Answers"]) != {c.id for c in q.scale}
        or any(not isinstance(c, dict) or set(c) != {"Display"} for c in raw["Answers"].values())
        or any(token in str(c.text) for c in q.scale for token in ("${", "{{", "{%", "{#"))
    ):
        return None
    return scale["Type"]


def checkbox_group_reversal(q, raw):
    """Read a shared reversal of complete choice groups, keyed by source ID."""
    from .questions import display

    groups = raw.get("ChoiceGroups")
    policy = _row_policy(raw.get("Randomization"))
    if (
        q.type != "multi_choice" or raw.get("QuestionType") != "MC"
        or raw.get("Selector") != "MAVR" or not isinstance(groups, dict) or len(groups) < 2
        or not isinstance(policy, dict) or policy.get("Type") != "Advanced"
        or policy.get("ConsistentScaleReversal") not in (True, "true")
        or policy.keys() - {"Type", "Advanced", "ConsistentScaleReversal", "TotalRandSubset"}
        or policy.get("TotalRandSubset") not in (None, "")
        or any(raw.get(k) for k in (
            "ChoiceDisplayLogic", "DynamicChoices", "DynamicChoicesData", "CarryForwardChoices",
            "DefaultChoices", "QuestionJS",
        ))
    ):
        return None
    layout = policy.get("Advanced")
    if (
        not isinstance(layout, dict) or layout.keys() - {
            "FixedOrder", "ScaleReversal", "RandomizeAll", "RandomSubSet", "Undisplayed", "TotalRandSubset",
        }
        or any(layout.get(k) for k in ("RandomizeAll", "RandomSubSet", "Undisplayed"))
        or layout.get("TotalRandSubset") not in (None, 0, "0", "")
        or position_list(layout.get("FixedOrder")) != ["{~ScaleReversal~}"] * len(groups)
    ):
        return None
    order = position_list(layout.get("ScaleReversal"))
    original = position_list(raw.get("ChoiceGroupOrder"))
    for ids in (order, original):
        if (not isinstance(ids, list) or not all(isinstance(v, str) for v in ids)
                or Counter(ids) != Counter(groups.keys())):
            return None

    # ChoiceOrder can be the old flat list from before grouping. Group order
    # comes from the reversal pool and member order from each group itself.
    result, ids, headings = [], [], set()
    for gid in order:
        group = groups[gid]
        if (
            not isinstance(group, dict) or set(group) != {"GroupLabel", "ChoiceGroupOrder", "Options"}
            or group["Options"] != {"Selection": "MAWithinQuestion"}
            or not isinstance(group["GroupLabel"], str)
            or re.search(r"<(?!/?(?:strong|b|span)\b)|[{}]", group["GroupLabel"], re.I)
        ):
            return None
        label = display(group["GroupLabel"])
        members = position_list(group["ChoiceGroupOrder"])
        if (not label or label in headings or not isinstance(members, list) or not members
                or not all(re.fullmatch("[1-9][0-9]*", str(cid)) for cid in members)):
            return None
        headings.add(label)
        keys = list(map(str, members))
        ids.extend(keys)
        result.append(dict(id=gid, label=label, choices=keys))
    choices = raw.get("Choices")
    if (
        not isinstance(choices, dict) or Counter(ids) != Counter(choices.keys())
        or Counter(ids) != Counter(c.id for c in q.choices)
        or not isinstance(raw.get("ChoiceOrder"), list)
        or Counter(ids) != Counter(map(str, raw["ChoiceOrder"]))
        or any(not isinstance(c, dict) or set(c) != {"Display"} or not isinstance(c["Display"], str)
               or not display(c["Display"]) or re.search(r"[{}]|<(?:img|iframe|video|audio|script)\b", c["Display"], re.I)
               for c in choices.values())
    ):
        return None
    return result


def choice_reversal(q, raw):
    """One fixed list of labels, flipped as a unit with the other scales."""
    policy = _row_policy(raw.get("Randomization"))
    if not (
        raw.get("QuestionType") == "MC" and q.type == "single_choice"
        and raw.get("Selector") in ("SAVR", "SAHR")
        and isinstance(policy, dict)
        and policy.get("ConsistentScaleReversal") in (True, "true")
        and isinstance(raw.get("Choices"), dict) and len(q.choices) >= 2
        and set(raw["Choices"]) == {c.id for c in q.choices}
        and all(isinstance(c, dict) and not c.get("TextEntry") and not c.get("DisplayLogic")
                for c in raw["Choices"].values())
        and not any(raw.get(k) for k in (
            "ChoiceGroups", "ChoiceDisplayLogic", "DynamicChoices", "DynamicChoicesData",
        ))
    ):
        return None
    layout = reversal_slots(q, raw)
    if layout and layout.order == [c.id for c in q.choices] and (
        len(layout.reversible) + len(layout.pinned) == len(layout.order)
    ):
        return layout
    return None


@dataclass(frozen=True)
class ReversibleSlots:
    order: list[str]
    pinned: list[str]
    reversible: list[str]
    consistent: bool


def matrix_reversal(q, raw):
    """Decode disjoint fixed, shuffled and reversible slots, keyed by statement ID."""
    if (
        raw.get("QuestionType") != "Matrix"
        or not (raw.get("Selector") == "Bipolar" and single_response_matrix(q, raw)
                or q.type == "matrix_single" and raw.get("Selector") == "Likert"
                and raw.get("SubSelector") == "SingleAnswer")
        or any(raw.get(k) for k in (
            "ChoiceGroups", "DynamicChoices", "DynamicChoicesData", "ChoiceDisplayLogic",
            "DynamicAnswers", "DynamicAnswersData", "CarryForwardChoices",
        ))
        or not isinstance(raw.get("Choices"), dict)
        or any(not isinstance(c, dict) or c.get("DisplayLogic") or c.get("TextEntry")
               for c in raw["Choices"].values())
        or any(mark in str(c.text) for c in q.choices for mark in ("${", "{{", "{%", "{#"))
    ):
        return None
    return reversal_slots(q, raw)


def reversal_slots(q, raw):
    policy = _row_policy(raw.get("Randomization"))
    if (
        not isinstance(policy, dict) or policy.get("Type") not in ("ScaleReversal", "Advanced")
        or policy.keys() - {"Type", "ConsistentScaleReversal", "Advanced", "TotalRandSubset"}
        or policy.get("TotalRandSubset") not in (None, "")
        or policy.get("ConsistentScaleReversal") not in (None, True, "true")
    ):
        return None
    ids = [c.id for c in q.choices]
    if not ids or sorted(ids) != sorted(raw["Choices"]):
        return None
    shared = policy.get("ConsistentScaleReversal") in (True, "true")
    layout = policy.get("Advanced")
    if policy["Type"] == "ScaleReversal":
        if layout is None:
            return ReversibleSlots(ids, [], ids, shared)
        return None
    if (
        not isinstance(layout, dict)
        or layout.keys() - {"FixedOrder", "ScaleReversal", "RandomizeAll",
                            "RandomSubSet", "TotalRandSubset", "Undisplayed"}
        or layout.get("RandomSubSet") or layout.get("Undisplayed")
        or layout.get("TotalRandSubset") not in (None, "", 0, "0")
    ):
        return None
    groups = [position_list(layout.get(k, [])) for k in ("FixedOrder", "RandomizeAll", "ScaleReversal")]
    if not all(isinstance(g, list) for g in groups):
        return None
    slots, shuffled, reversible = ([str(i) for i in group] for group in groups)
    flip, draw = "{~ScaleReversal~}", "{~Randomized~}"
    pinned = [i for i in slots if i not in (flip, draw)]
    if (
        len(reversible) < 2 or slots.count(flip) != len(reversible)
        or slots.count(draw) != len(shuffled)
        or sorted(pinned + reversible + shuffled) != sorted(ids)
    ):
        return None
    pools = {flip: iter(reversible), draw: iter(shuffled)}
    order = [next(pools[s]) if s in pools else s for s in slots]
    return ReversibleSlots(order, pinned, reversible, shared)


def matrix_row_layout(q, raw):
    """Return the visible row IDs in slot order and the IDs fixed in place."""
    if single_response_matrix(q, raw) or (
        q.type == "matrix_multi" and raw.get("Selector") in ("Likert", "Profile")
        and raw.get("SubSelector") == "MultipleAnswer"
    ):
        return static_row_layout(q, raw, allow_write_in=raw.get("Selector") == "Likert")
    return None


def single_response_matrix(q, raw):
    if raw.get("QuestionType") == "Matrix" and raw.get("Selector") == "Bipolar":
        return raw.get("SubSelector") in (None, "SingleAnswer")
    return (
        q.type == "matrix_single"
        and raw.get("Selector") in ("Likert", "Profile")
        and raw.get("SubSelector") in ("SingleAnswer", "DL", "DND", "SACV")
    )


def _edited_pool(raw, ids, slots, pool, pinned):
    """Reconcile one saved shuffle with removed IDs and a newer fixed tail."""
    marker = "{~Randomized~}"
    original = pool + pinned
    live = set(ids)
    retired = set(original) - live
    if (
        not retired or not pinned or len(pool) < 2
        or raw.get("QuestionType") not in ("Matrix", "MC")
        or len(original) != len(set(original))
        or slots.count(marker) != len(pool)
    ):
        return None
    start = slots.index(marker)
    if slots[start:start + len(pool)] != [marker] * len(pool):
        return None
    limit = str(raw.get("NextChoiceId", ""))
    if (
        not re.fullmatch(r"[1-9][0-9]{0,11}", limit)
        or any(not re.fullmatch(r"[1-9][0-9]{0,11}", cid) or int(cid) >= int(limit)
               for cid in original + ids)
    ):
        return None
    extra = [cid for cid in ids if cid not in original]
    if extra and min(map(int, extra)) <= max(map(int, original)):
        return None
    before = [cid for cid in pinned[:start] if cid in live]
    after = [cid for cid in pinned[start:] if cid in live]
    remaining = [cid for cid in pool if cid in live]
    if not remaining or (len(remaining) == 1 and raw["QuestionType"] != "MC"):
        return None
    # Positions inside the pool can differ from ChoiceOrder. Surviving
    # fixed choices must still delimit exactly the same run. Never assign
    # a new ID to an old slot by its label or its ordinal position.
    end = len(before) + len(remaining)
    if (
        ids[:len(before)] != before or ids[end:] != after + extra
        or set(ids[len(before):end]) != set(remaining)
    ):
        return None
    return before + remaining + after + extra, set(before + after + extra)


def static_row_layout(q, raw, *, allow_write_in=False):
    """Decode source positions, the permuted pool, and fixed choice IDs."""
    policy = _row_policy(raw.get("Randomization"))
    if (
        not isinstance(policy, dict)
        or policy.keys() - {"Type", "Advanced", "TotalRandSubset"}
        or policy.get("TotalRandSubset") not in (None, "")
        or any(
            raw.get(k)
            for k in (
                "DynamicChoices",
                "DynamicChoicesData",
                "DynamicAnswers",
                "DynamicAnswersData",
                "ChoiceDisplayLogic",
            )
        )
        or any(
            not isinstance(row, dict)
            or row.get("DisplayLogic")
            or (flagged(row.get("TextEntry")) and not allow_write_in)
            for row in choice_definitions(raw).values()
        )
    ):
        return None
    scale = _row_policy(raw.get("AnswerRandomization"))
    if (scale and scale != {"TotalRandSubset": ""} and not simple_order(scale, "None")
            and not matrix_column_order(q, raw)):
        return None
    ids = [choice.id for choice in q.choices]
    if len(set(ids)) != len(ids):
        return None
    kind, advanced = policy.get("Type"), policy.get("Advanced")
    if advanced is None and kind in ("None", "All"):
        return ids, set(ids) if kind == "None" else set()
    if kind != "Advanced" or not isinstance(advanced, dict):
        return None
    if (
        advanced.keys()
        - {
            "FixedOrder",
            "RandomizeAll",
            "RandomSubSet",
            "ScaleReversal",
            "Undisplayed",
            "TotalRandSubset",
        }
        or any(advanced.get(k) for k in ("RandomSubSet", "ScaleReversal"))
        or advanced.get("TotalRandSubset") not in (None, "", 0, "0")
    ):
        return None
    slots = position_list(advanced.get("FixedOrder"))
    pool = position_list(advanced.get("RandomizeAll", []))
    hidden = position_list(advanced.get("Undisplayed", []))
    if not slots or not all(isinstance(ids, list) for ids in (slots, pool, hidden)):
        return None
    marker = "{~Randomized~}"
    pinned = [str(slot) for slot in slots if slot != marker]
    pool = [str(cid) for cid in pool]
    complete = (
        not hidden and set(ids) == set(choice_definitions(raw))
        and isinstance(raw.get("ChoiceOrder"), list)
        and ids == list(map(str, raw["ChoiceOrder"]))
    )
    # An old identity layout can outlive deleted rows. With no draw or
    # custom order, keep later insertions in the authored ChoiceOrder if
    # every surviving original row still agrees with that identity layout.
    if (
        complete and raw.get("QuestionType") == "Matrix"
        and raw.get("Selector") == "Likert" and not pool
        and pinned == [str(i + 1) for i in range(len(slots))]
        and set(pinned) - set(ids) and set(ids) - set(pinned)
    ):
        originals, live = set(pinned), set(ids)
        survivors = [cid for cid in ids if cid in originals]
        counter = str(raw.get("NextChoiceId", ""))
        if (
            len(survivors) >= 2
            and survivors == [cid for cid in pinned if cid in live]
            and re.fullmatch(r"[1-9][0-9]{0,11}", counter)
            and all(re.fullmatch(r"[1-9][0-9]{0,11}", cid) and int(cid) < int(counter)
                    for cid in ids + pinned)
        ):
            return ids, set(ids)
    if complete and (raw.get("QuestionType") == "Matrix" or set(ids) - set(pool + pinned)):
        edited = _edited_pool(raw, ids, slots, pool, pinned)
        if edited is not None:
            return edited
    # Choices added after saving a shuffle can be absent from its slots.
    # Require an intact prefix of ChoiceOrder and a strictly newer suffix.
    # Removed entries within a single matrix pool consume no positions.
    if complete and raw.get("QuestionType") in ("MC", "Matrix") and len(pool) >= 2:
        source = set(pinned + pool)
        live = set(ids)
        extra = [cid for cid in ids if cid not in source]
        counter = str(raw.get("NextChoiceId", ""))
        # A later edit can insert choices immediately before an intact
        # fixed suffix (often Other and Decline). Only infer fixed positions
        # if the original pool and suffix match ChoiceOrder exactly. Never
        # grow the random pool, move an explicit pin or bridge missing IDs.
        if (
            raw["QuestionType"] == "MC" and extra and pinned
            and slots == [marker] * len(pool) + pinned
            and ids == pool + extra + pinned
            and re.fullmatch(r"[1-9][0-9]{0,11}", counter)
            and all(re.fullmatch(r"[1-9][0-9]{0,11}", cid) for cid in ids)
            and max(map(int, source)) < min(map(int, extra))
            and max(map(int, extra)) < int(counter)
        ):
            return ids, set(extra + pinned)
        if (
            extra and extra == ids[-len(extra):]
            and slots.count(marker) == len(pool) and len(source) == len(slots)
            and all(re.fullmatch(r"[1-9][0-9]{0,11}", cid) for cid in source | live)
            and min(map(int, extra)) > max(map(int, source))
            and ("NextChoiceId" not in raw or (
                re.fullmatch(r"[1-9][0-9]{0,11}", counter) and int(counter) > max(map(int, extra))
            ))
        ):
            if source - live:
                if raw["QuestionType"] != "Matrix" or pinned or not counter:
                    return None
                pool = [cid for cid in pool if cid in live]
                if len(pool) < 2:
                    return None
                slots = [marker] * len(pool)
            slots = [*slots, *extra]
            pinned.extend(extra)
    # Surplus placeholders in a single run cannot affect which side
    # of a fixed choice or matrix row any live member appears on.
    if (
        complete and raw.get("QuestionType") in ("MC", "Matrix") and pinned
        and slots.count(marker) > len(pool) >= 2 and sorted(pinned + pool) == sorted(ids)
    ):
        start = slots.index(marker)
        end = start + slots.count(marker)
        if slots[start:end] == [marker] * (end - start):
            slots = slots[:start + len(pool)] + slots[end:]
    # Removing a row in the editor can leave unused shuffle slots or old
    # IDs in an all-random layout. Restrict the permutation to the live rows
    # only when the definitions, authored order and pool agree on every row.
    if (
        raw.get("QuestionType") in ("Matrix", "Slider") and not pinned and not hidden
        and len(slots) > len(ids) and len(slots) >= len(pool)
        and len(pool) == len(set(pool))
        and all(cid.isascii() and cid.isdecimal() for cid in pool)
        and complete and set(ids) <= set(pool)
    ):
        return ids, set()
    if raw.get("QuestionType") == "MC" and not hidden:
        # Qualtrics can leave retired IDs in both the fixed positions and
        # the pool. Require a complete live inventory and evidence that each
        # extra ID was issued. A shorter pool spanning separate runs would
        # leave the positions of the intervening fixed choices ambiguous.
        source = pinned + pool
        live = set(ids)
        next_id = str(raw.get("NextChoiceId", ""))
        if (
            len(source) > len(ids)
            and len(set(source)) == len(source)
            and live < set(source)
            and complete
            and re.fullmatch(r"[1-9][0-9]*", next_id)
            and all(
                re.fullmatch(r"[1-9][0-9]*", cid)
                and (len(cid), cid) < (len(next_id), next_id)
                for cid in source
            )
            and slots.count(marker) == len(pool)
        ):
            if not live.issuperset(pool):
                start = slots.index(marker)
                if slots[start : start + len(pool)] != [marker] * len(pool):
                    return None
            shuffled = iter(pool)
            ordered = (next(shuffled) if slot == marker else str(slot) for slot in slots)
            return [cid for cid in ordered if cid in live], live.intersection(pinned)
    if slots.count(marker) != len(pool) or sorted(
        pinned + pool + [str(cid) for cid in hidden]
    ) != sorted(ids):
        return None
    shuffled = iter(pool)
    return [next(shuffled) if slot == marker else str(slot) for slot in slots], set(
        pinned
    )


def appended_choice_ids(q, raw, pinned_choices):
    """Separate inferred fixed positions from explicitly authored pins."""
    policy = raw.get("Randomization")
    if not isinstance(policy, dict) or policy.get("Type") != "Advanced":
        return []
    if pinned_choices is not None:
        ordered, fixed = [c.id for c in q.choices], pinned_choices
    else:
        layout = matrix_row_layout(q, raw)
        if not layout:
            return []
        ordered, fixed = layout
    slots = set(map(str, position_list(policy["Advanced"]["FixedOrder"])))
    return [cid for cid in ordered if cid in fixed and cid not in slots]


def conditional_checkbox_slots(compiler, q, raw):
    """Filter fixed choices by submitted field values before shuffling the pool."""
    from .logic import boolean_expression
    from .treatment import field_predicate

    policy = raw.get("Randomization")
    if (
        q.type != "multi_choice" or raw.get("Selector") not in ("MAVR", "MAHR")
        or not isinstance(policy, dict) or policy.get("Type") != "Advanced"
        or not isinstance(raw.get("Choices"), dict)
        or any(raw.get(k) for k in ("ChoiceGroups", "ChoiceRandomization", "ChoiceDisplayLogic"))
        or any(not isinstance(c.text, str) or re.search(r"[{}<>]", c.text) for c in q.choices)
        or compiler.scripted
    ):
        return None

    def field_check(test):
        field = test.get("LeftOperand")
        if (
            test.get("Type") != "Expression" or test.get("LogicType") != "EmbeddedField"
            or test.get("Operator") not in ("EqualTo", "NotEqualTo")
            or not isinstance(field, str) or field not in compiler.fields
            or test.keys() - {"Type", "LogicType", "Operator", "LeftOperand", "RightOperand",
                              "Description", "Conjunction", "Conjuction"}
        ):
            return None
        rule = field_predicate(test, compiler.fields, compiler.guaranteed_field_domains,
                               recipient_fields=compiler.recipient_fields)
        name = compiler.fields[field][0]
        token = "{{ " + name + ".answer }}"
        if not rule or not rule.startswith(token) or any(c in rule[len(token):] for c in "{}"):
            return None
        return f"({name} is defined and {name}.answer{rule[len(token):]})"

    choices = {}
    conditions = {}
    for cid, choice in raw["Choices"].items():
        if not isinstance(choice, dict):
            return None
        choices[cid] = dict(choice)
        if "DisplayLogic" in choice:
            logic = choices[cid].pop("DisplayLogic")
            expression = boolean_expression(logic, field_check)
            if not expression or flagged(choice.get("TextEntry")):
                return None
            conditions[cid] = expression
    if not conditions:
        return None
    ordered, pins = choice_slot_order(q, dict(raw, Choices=choices))
    if (
        not pins or not conditions.keys() <= pins or len(q.choices) != len(ordered.choices)
        or sum(flagged(c.get("TextEntry")) for c in choices.values()) > 1
        or any(flagged(c.get("ExclusiveAnswer")) for c in choices.values())
        or len(ordered.choices) - len(pins) < 2
    ):
        return None
    return ordered, pins, conditions


def choice_slot_order(q, raw):
    """Arrange the source choices in their authored slots and retain the fixed IDs."""
    if groups := checkbox_group_reversal(q, raw):
        by_id = {c.id: c for c in q.choices}
        return replace(q, choices=[by_id[cid] for group in groups for cid in group["choices"]]), None
    policy = raw.get("Randomization")
    if (
        raw.get("QuestionType") != "MC"
        or raw.get("Selector") == "NPS"
        or q.type not in ("single_choice", "multi_choice")
        or not isinstance(policy, dict)
        or policy.get("Type") not in ("Advanced", "All")
        or any("{{" in str(c.text) for c in q.choices)
        or (q.type != "single_choice" and any("${" in str(c.text) for c in q.choices))
    ):
        return q, None
    variants = choice_definitions(raw)
    if not isinstance(variants, dict) or not all(isinstance(v, dict) for v in variants.values()):
        return q, None
    entries = [v for v in variants.values() if flagged(v.get("TextEntry"))]
    if policy.get("Type") == "All":
        # Plain static options already go through simple_choice_draw.
        # A write-in must travel with its own stable, visible option.
        ids = [c.id for c in q.choices]
        if (
            not entries or not simple_order(policy, "All")
            or raw.get("ChoiceGroups") or raw.get("ChoiceRandomization")
            or not isinstance(raw.get("ChoiceOrder"), list)
            or ids != list(map(str, raw["ChoiceOrder"])) or set(ids) != set(variants)
            or any("${" in str(c.text) for c in q.choices)
        ):
            return q, None
    if any(e.get("TextEntryValidation") not in (None, "", "None") for e in entries):
        return q, None
    layout = static_row_layout(q, raw, allow_write_in=True)
    if layout is None:
        return q, None
    ordered, pinned = layout
    if len(ordered) < 2:
        return q, None
    choices = {choice.id: choice for choice in q.choices}
    if len(ordered) != len(choices) and any("${" in str(c.text) for c in q.choices):
        # Keep hidden or missing choices under review for piped option sets.
        return q, None
    return replace(q, choices=[choices[cid] for cid in ordered]), pinned


@dataclass(frozen=True)
class ChoiceSubset:
    ids: tuple[str, ...]
    count: int
    balanced: bool
    slots: tuple[str, ...] = ()
    fixed_export_ids: tuple[tuple[str, str], ...] = ()


def choice_subset(q, raw):
    """Resolve a static subset with hidden IDs or balanced membership."""
    if q.type != "single_choice" or raw.get("QuestionType") != "MC" or raw.get("Selector") == "NPS":
        return None
    return static_subset(q, raw)


def row_subset(q, raw):
    """Sample whole slider rows or Likert rows with optional fixed slots."""
    matrix = (
        q.type == "matrix_single" and raw.get("Selector") == "Likert"
        and raw.get("SubSelector") == "SingleAnswer"
    )
    slider = q.type == "slider" and raw.get("Selector") in ("HSLIDER", "HBAR")
    if not (matrix or slider) or raw.get("AnswerRandomization"):
        return None
    policy = _row_policy(raw.get("Randomization"))
    if not isinstance(policy, dict):
        return None
    if raw["Randomization"].get("EvenPresentation") in (False, "false"):
        policy["EvenPresentation"] = False
    elif policy.get("EvenPresentation") not in (True, "true"):
        return None
    if slider and policy.get("Type") == "SubSet":
        count = str(policy.get("TotalRandSubset"))
        order = raw.get("ChoiceOrder")
        if (
            policy.keys() - {"Type", "Advanced", "TotalRandSubset", "EvenPresentation"}
            or policy.get("Advanced") is not None or policy["EvenPresentation"] is not False
            or not re.fullmatch(r"[1-9][0-9]{0,8}", count) or int(count) >= len(q.choices)
            or not isinstance(order, list) or list(map(str, order)) != [c.id for c in q.choices]
            or not isinstance(raw.get("Choices"), dict) or set(raw["Choices"]) != set(map(str, order))
        ):
            return None
        policy = dict(Type="Advanced", EvenPresentation=False, Advanced=dict(
            FixedOrder=["{~SubSet~}"] * int(count), RandomSubSet=order, TotalRandSubset=count,
        ))
    sample = static_subset(q, {**raw, "Randomization": policy}, allow_fixed=matrix)
    if (
        sample and sample.count < len(sample.ids) and not policy["Advanced"].get("Undisplayed")
        and all(c.id.isascii() and c.id.isdecimal() for c in q.choices)
    ):
        return sample
    return None


def sampled_matrix_keys(question, raw, item):
    """Recognize the saved response keys of an imported sampled grid."""
    if (
        item.question_type == "matrix" and isinstance(item.question_items, str)
        and item.item_labels and row_subset(question, raw)
    ):
        keys = {c.id: "row_" + c.id for c in question.choices}
        if set(keys.values()) == set(item.item_labels):
            return keys
    return None


def _fixed_export_ids(raw, source, ids, fixed):
    """Trace stale fixed slots through a complete, numbered row export schema."""
    tags = raw.get("ChoiceDataExportTags")
    label = raw.get("DataExportTag")
    if (
        not isinstance(tags, dict) or set(tags) != set(source)
        or not isinstance(label, str) or not re.fullmatch(r"[A-Za-z][\w-]*", label, re.ASCII)
        or not fixed or not (set(fixed) - set(source))
        or not isinstance(raw.get("ChoiceOrder"), list)
        or list(map(str, raw["ChoiceOrder"])) != source
        or set(choice_definitions(raw)) != set(source)
        or len(set(source)) != len(source)
    ):
        return None
    prefix = label.replace("-", "_") + "_"
    by_export = {}
    for cid in source:
        tag = tags[cid]
        if not isinstance(tag, str) or not tag.startswith(prefix):
            return None
        identifier = tag[len(prefix):]
        if not re.fullmatch(r"[1-9][0-9]*", identifier) or identifier in by_export:
            return None
        by_export[identifier] = cid
    # A partial match could move a sampled row to an always-visible slot.
    # Every pool member must retain its exact ID and every slot a unique tag.
    if sorted([*ids, *fixed]) != sorted(by_export) or any(by_export[k] != k for k in ids):
        return None
    return {key: by_export[key] for key in fixed}


def static_subset(q, raw, *, allow_fixed=False):
    """Check a single pool with one sample token per visible slot."""
    policy = raw.get("Randomization")
    if (
        not isinstance(policy, dict)
        or policy.get("Type") != "Advanced"
        or policy.keys() - {"Type", "Advanced", "EvenPresentation", "TotalRandSubset"}
        or policy.get("TotalRandSubset") not in (None, "")
    ):
        return None
    layout = policy.get("Advanced")
    even = policy.get("EvenPresentation", False)
    definitions = choice_definitions(raw)
    if (
        not isinstance(layout, dict) or not layout.get("RandomSubSet")
        or not isinstance(definitions, dict)
        or not (layout.get("Undisplayed") or "EvenPresentation" in policy)
        or even not in (False, "false", True, "true")
        or layout.keys() - {
            "FixedOrder", "RandomSubSet", "RandomizeAll", "ScaleReversal",
            "Undisplayed", "TotalRandSubset",
        }
        or layout.get("RandomizeAll") or layout.get("ScaleReversal")
        or any(raw.get(k) for k in (
            "DynamicChoices", "DynamicChoicesData", "ChoiceDisplayLogic",
            "DynamicAnswers", "DynamicAnswersData", "DefaultChoices",
        ))
        or any(
            not isinstance(c, dict) or flagged(c.get("TextEntry")) or c.get("DisplayLogic")
            for c in definitions.values()
        )
        or any(token in str(c.text) for c in q.choices for token in ("${", "{{", "{%", "{#"))
    ):
        return None
    slots = position_list(layout.get("FixedOrder"))
    pool = position_list(layout.get("RandomSubSet"))
    hidden = position_list(layout.get("Undisplayed", []))
    if not all(isinstance(v, list) for v in (slots, pool, hidden)):
        return None
    ids = tuple(map(str, pool))
    source = [c.id for c in q.choices]
    count = slots.count("{~SubSet~}")
    fixed = [str(cid) for cid in slots if cid != "{~SubSet~}"]
    aliases = {}
    if allow_fixed and not hidden and even in (True, "true") and set(fixed) - set(source):
        aliases = _fixed_export_ids(raw, source, ids, fixed)
        if not aliases:
            return None
        slots = [aliases.get(str(cid), cid) for cid in slots]
        fixed = list(aliases.values())
    if (
        not 1 <= count <= len(ids)
        or (fixed and not allow_fixed)
        or str(layout.get("TotalRandSubset")) != str(count)
        or len(set(source)) != len(source)
        or sorted([*ids, *fixed, *map(str, hidden)]) != sorted(source)
    ):
        return None
    balanced = even in (True, "true") and count < len(ids)
    if balanced and any(not cid.isascii() or not cid.isdecimal() for cid in ids):
        return None
    return ChoiceSubset(
        ids, count, balanced, tuple(map(str, slots)) if allow_fixed else (), tuple(aliases.items())
    )


def shuffles_budget(raw):
    """A text-entry total may reorder the whole option list, never sample it."""
    validation = raw.get("Validation")
    settings = validation.get("Settings") if isinstance(validation, dict) else None
    return (
        raw.get("QuestionType") == "CS" and raw.get("SubSelector") == "TX"
        and raw.get("Selector") in ("VR", "HR", "VRTL", "HRTL")
        and isinstance(settings, dict) and settings.get("Type") == "ChoicesTotal"
        and not raw.get("ChoiceRandomization")
        and raw.get("AnswerRandomization") in (None, {}, {"TotalRandSubset": ""})
        and simple_order(_row_policy(raw.get("Randomization")), "All")
    )


def simple_choice_draw(q, raw):
    """Return the full shuffle or subset size for a static MC."""
    policy = _row_policy(raw.get("Randomization"))
    if (
        q.type not in ("single_choice", "multi_choice")
        or not isinstance(policy, dict)
        or set(policy) - {"Type", "Advanced", "TotalRandSubset"}
        or any(
            raw.get(k)
            for k in ("DynamicChoices", "DynamicChoicesData", "ChoiceDisplayLogic")
        )
        or any(flagged(c.get("TextEntry")) for c in choice_definitions(raw).values())
    ):
        return False, None
    if q.type == "multi_choice":
        if simple_order(policy, "All"):
            return True, None
        validation = raw.get("Validation")
        settings = validation.get("Settings") if isinstance(validation, dict) else None
        if (not isinstance(settings, dict) or settings.get("Type") != "ChoiceRange" or settings.get("ForceResponse") != "ON"
                or settings.get("ForceResponseType") not in (None, "ON")
                or settings.keys() - {"Type", "ForceResponse", "ForceResponseType", "MinChoices", "MaxChoices"}
                or not all(re.fullmatch(r"[0-9]{1,6}", str(settings.get(k))) for k in ("MinChoices", "MaxChoices"))
                or not 1 <= int(settings["MinChoices"]) <= int(settings["MaxChoices"])
                or any(raw.get(k) for k in ("ChoiceGroups", "DefaultChoices", "ChoiceRandomization"))
                or any(flagged(c.get("ExclusiveAnswer")) or c.get("DisplayLogic")
                       for c in choice_definitions(raw).values())):
            return False, None
    advanced = policy.get("Advanced")
    if advanced:
        if (
            policy.get("Type") != "Advanced" or not isinstance(advanced, dict)
            or policy.get("TotalRandSubset") not in (None, "")
            or advanced.keys() - {"FixedOrder", "RandomSubSet", "RandomizeAll", "ScaleReversal", "Undisplayed", "TotalRandSubset"}
            or any(advanced.get(k) for k in ("RandomizeAll", "ScaleReversal", "Undisplayed"))
        ):
            return False, None
        slots = position_list(advanced.get("FixedOrder"))
        pool = position_list(advanced.get("RandomSubSet"))
        if (not isinstance(slots, list) or not slots or set(map(str, slots)) != {"{~SubSet~}"}
                or not isinstance(pool, list) or len(slots) > len(pool)
                or sorted(map(str, pool)) != sorted(c.id for c in q.choices)
                or str(advanced.get("TotalRandSubset")) != str(len(slots))):
            return False, None
        return False, len(slots)
    count = policy.get("TotalRandSubset")
    if policy.get("Type") == "All" and count in (None, ""):
        return True, None
    if (
        policy.get("Type") == "SubSet"
        and str(count).isascii()
        and str(count).isdecimal()
    ):
        size = int(count)
        if 1 <= size <= len(q.choices):
            return False, size
    return False, None


@dataclass
class CheckboxChoices:
    choices: dict[str, str]
    write_in_id: str | None = None
    write_in_options: dict[str, str] | None = None

    def encode(self, answer):
        """Return selected source IDs and any text attached to the write-in choice."""
        if answer is None:
            return None
        if not isinstance(answer, list):
            raise ValueError("Expected a list of checkbox answer labels")
        ids = {label: cid for cid, label in self.choices.items()}
        prefix = (
            f"{self.choices[self.write_in_id]}:"
            if self.write_in_id is not None
            else None
        )
        selected = []
        values = {}
        for label in answer:
            if self.write_in_options:
                from edsl.questions.write_in_options import split_write_in

                owner, text = split_write_in(label, ids, self.write_in_options)
                cid = ids[owner]
                if text is not None:
                    values[cid] = text
            elif label in ids:
                cid = ids[label]
            elif prefix and label.casefold().startswith(prefix.casefold()):
                cid = self.write_in_id
                values[cid] = label[len(prefix) :].strip()
            else:
                raise ValueError(f"Unknown checkbox choice {label!r}")
            if cid in selected:
                raise ValueError(f"Multiple answers for a single source choice {cid}")
            selected.append(cid)
        return {"selected": selected, "write_ins": values}


def selected_options(parent):
    """Pipe option identities only. Inline write-in text stays on its source."""
    from ...surveys.in_page_conditions import literal

    value = parent.question_name + ".answer"
    scalar = parent.question_type in ("multiple_choice", "multiple_choice_with_other")
    if parent.question_type in ("multiple_choice_with_other", "checkbox_with_other"):
        labels = "[" + literal(parent.other_option_text) + "]"
        if scalar:
            value += " | selected_choice(" + labels + ")"
        else:
            value += " | map('selected_choice', " + labels + ") | list"
    return "{{ " + ("[" + value + "]" if scalar else value) + " }}"


def selection_identity(parent, source, target, kind):
    """Accept only a complete identity recode and a distinguishable Other label."""
    codes = target.get("RecodeValues")
    if kind != "rank" and codes:
        if not isinstance(source.get("Choices"), dict) or codes != {
            "x" + str(key): str(key) for key in source["Choices"]
        }:
            return False
    if parent.question_type not in ("multiple_choice_with_other", "checkbox_with_other"):
        return True
    other = parent.other_option_text
    return (
        kind == "single_choice" and not parent.use_code and not getattr(parent, "option_content", None)
        and other and parent.question_options and other == parent.question_options[-1]
        and not any(label.startswith(other + ":") for label in parent.question_options)
    )


def selected_rank_source(raw):
    """A required set of number boxes fed solely by a submitted checkbox."""
    if (raw.get("QuestionType") != "RO" or raw.get("Selector") not in ("VR", "HR")
            or raw.get("SubSelector") != "TX" or any(raw.get(k) for k in (
                "RecodeValues", "VariableNaming", "ChoiceDataExportTags", "CarryForwardChoices",
                "DisplayLogic", "AnswerRandomization", "ClarifyingSymbol", "Labels",
            ))):
        return None
    return _choice_group_source(raw, "SelectedChoices", rank_boxes=True)


def selected_choice_source(raw):
    """A follow-up fed exclusively by a submitted selection."""
    return _choice_group_source(raw, "SelectedChoices")


def entered_rank_source(raw, *, filtered=False):
    """Optional select-box ranking of form entries, possibly through a Likert row."""
    if (
        raw.get("QuestionType") != "RO" or raw.get("Selector") != "SB"
        or raw.get("SubSelector") not in (None, "")
        or any(raw.get(k) for k in (
            "VariableNaming", "ChoiceDataExportTags", "CarryForwardChoices", "AnswerRandomization",
        ))
        or (raw.get("DisplayLogic") and not filtered)
        or not isinstance(raw.get("Validation"), dict)
    ):
        return None
    settings = raw["Validation"].get("Settings")
    if (not isinstance(settings, dict) or settings.get("Type") != "None"
            or settings.get("ForceResponse") not in (None, "OFF")):
        return None
    group = "SelectedChoicesForAnswer/[0-9]+" if filtered else "EnteredChoicesTextEntry"
    return _choice_group_source(raw, group, form=True, rank_boxes=True)


def form_choice_source(raw):
    """A radio, checkbox or ranking supplied by a submitted form."""
    if not raw.get("DynamicChoices") or raw.get("QuestionType") not in ("RO", "MC"):
        return None
    if raw.get("QuestionType") == "RO" and raw.get("Selector") == "SB":
        return entered_rank_source(raw)
    if any(raw.get(k) for k in (
        "RecodeValues", "VariableNaming", "ChoiceDataExportTags", "CarryForwardChoices", "DisplayLogic",
    )):
        return None
    if raw.get("Choices") or raw.get("ChoiceOrder"):
        from .questions import display

        options = raw.get("Choices")
        order = raw.get("ChoiceOrder")
        if (
            not isinstance(options, dict) or not isinstance(order, list) or not order
            or len(order) != len(options) or set(map(str, order)) != set(options)
            or any(
                not isinstance(key, str) or not re.fullmatch(r"[0-9]+", key) or not isinstance(cell, dict)
                or set(cell) != {"Display"} or not isinstance(cell["Display"], str)
                or not display(cell["Display"]) or re.search(r"[{}]|<(?:img|script|iframe|video|object)\b", cell["Display"], re.I)
                for key, cell in options.items()
            )
        ):
            return None
        raw = dict(raw, Choices=None, ChoiceOrder=None)
    return _choice_group_source(raw, "(?:All|Entered)ChoicesTextEntry", form=True)


def _choice_group_source(raw, group, *, form=False, rank_boxes=False):
    rank = rank_boxes or (raw.get("QuestionType") == "RO" and raw.get("Selector") == "DND")
    dynamic = raw.get("DynamicChoices")
    if (
        not (rank or (
            raw.get("QuestionType") == "MC"
            and raw.get("Selector") in ("MAVR", "MACOL", "MAHR", "SAVR", "SACOL", "SAHR")
        ))
        or raw.get("SubSelector") not in (None, "TX")
        or not isinstance(dynamic, dict)
        or dynamic.keys() - {"DynamicType", "Locator", "Type", "Description"}
        or dynamic.get("DynamicType") != "ChoiceGroup"
        or dynamic.get("Type") != "Dynamic"
        or not isinstance(dynamic.get("Locator"), str)
        or any(raw.get(k) for k in (
            "Choices", "ChoiceOrder", "DynamicChoicesData", "DynamicAnswers",
            "DynamicAnswersData", "ChoiceDisplayLogic", "DefaultChoices", "GradingData",
            "ChoiceRandomization", "QuestionJS", "SkipLogic",
            "InPageDisplayLogic", "Language", "ChoiceGroups",
            "ExclusiveAnswer", "Answers", "AnswerOrder",
        ))
        or (not rank and raw.get("RecodeValues") and not isinstance(raw["RecodeValues"], dict))
        or (raw.get("DisplayLogic") and not rank)
        or (raw.get("Randomization") and not (
            simple_order(raw["Randomization"], "None")
            or (not rank and simple_order(raw["Randomization"], "All"))
        ))
    ):
        return None
    validation = raw.get("Validation") or {}
    if not isinstance(validation, dict) or validation.keys() - {"Settings"}:
        return None
    settings = validation.get("Settings") or {}
    if (
        not isinstance(settings, dict)
        or settings.keys() - {"Type", "ForceResponse", "ForceResponseType"}
        or settings.get("Type") not in (None, "None")
        or settings.get("ForceResponse") not in (None, "OFF", "ON", "RequestResponse")
        or (settings.get("ForceResponse") in ("ON", "RequestResponse") and settings.get("Type") != "None")
        or settings.get("ForceResponseType") not in (None, "OFF", "ON", "RequestResponse")
        or (rank and not form and (
            settings.get("ForceResponse") != "ON"
            or settings.get("ForceResponseType") not in (None, "ON")
        ))
    ):
        return None
    match = re.fullmatch(r"q://([^/{}]+)/ChoiceGroup/" + group, dynamic["Locator"])
    return match[1] if match else None
