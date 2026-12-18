"""Restore absent Qualtrics choice and row layouts with author-supplied evidence."""

from copy import deepcopy

from .randomization import position_list


def _ids(value):
    cells = position_list(value)
    if not isinstance(cells, list) or not all(type(v) in (str, int) and str(v) for v in cells):
        return None
    return list(map(str, cells))


def _missing(raw):
    policy = raw.get("Randomization")
    if (
        not isinstance(policy, dict)
        or policy.get("Type") != "Advanced"
        or policy.get("Advanced") is not None
        or policy.get("TotalRandSubset") not in (None, "")
        or policy.keys()
        - {"Type", "Advanced", "TotalRandSubset", "EvenPresentation", "ConsistentScaleReversal"}
        or raw.get("DynamicChoices")
        or raw.get("DynamicChoicesData")
    ):
        return None
    choices = raw.get("Choices")
    order = _ids(raw.get("ChoiceOrder"))
    if (
        order
        and len(order) > 1
        and isinstance(choices, dict)
        and len(order) == len(choices)
        and set(order) == set(choices)
    ):
        return order


def _complete(policy, ids, raw):
    """Require exact coverage. Do not repair stale slots in the supplied evidence."""
    if not isinstance(policy, dict):
        return False
    if any(
        flag in policy and type(policy[flag]) is not bool and policy[flag] not in ("true", "false")
        for flag in ("EvenPresentation", "ConsistentScaleReversal")
    ):
        return False
    if policy.get("Type") in ("All", "None"):
        # A confirmed full order has no reversing slots. An old consistency
        # flag still belongs in the manifest and must match the export.
        return set(policy) == {"Type"} or (
            raw.get("QuestionType") in ("Matrix", "MC")
            and set(policy) == {"Type", "ConsistentScaleReversal"}
            and raw["Randomization"].get("ConsistentScaleReversal") in (True, "true")
            and policy["ConsistentScaleReversal"] in (True, "true")
        )
    if (
        policy.get("Type") != "Advanced"
        or policy.keys()
        - {"Type", "Advanced", "EvenPresentation", "ConsistentScaleReversal", "TotalRandSubset"}
        or policy.get("TotalRandSubset") not in (None, "")
    ):
        return False
    layout = policy.get("Advanced")
    if not isinstance(layout, dict) or layout.keys() - {
        "FixedOrder",
        "RandomizeAll",
        "RandomSubSet",
        "TotalRandSubset",
        "ScaleReversal",
        "Undisplayed",
    }:
        return False
    slots = _ids(layout.get("FixedOrder"))
    hidden = _ids(layout.get("Undisplayed", []))
    if (
        not slots
        or hidden is None
        or any(cid in ("{~Randomized~}", "{~ScaleReversal~}", "{~SubSet~}") for cid in ids)
    ):
        return False
    total = layout.get("TotalRandSubset")
    if total in ("", None):
        total = 0
    if type(total) not in (int, str) or str(total) != str(slots.count("{~SubSet~}")):
        return False
    members = list(hidden)
    for key, marker in (
        ("RandomizeAll", "{~Randomized~}"),
        ("ScaleReversal", "{~ScaleReversal~}"),
        ("RandomSubSet", "{~SubSet~}"),
    ):
        pool = _ids(layout.get(key, []))
        count = slots.count(marker)
        if (
            pool is None
            or len(pool) < count
            or (len(pool) != count and not (key == "RandomSubSet" and count))
        ):
            return False
        members.extend(pool)
        slots = [s for s in slots if s != marker]
    return sorted(members + slots) == sorted(ids)


def restore_choice_layouts(data, supplied):
    """Return the compiler's input and the reusable layout manifest, leaving data untouched."""
    supplied = {} if supplied is None else supplied
    if not isinstance(supplied, dict) or not all(isinstance(k, str) for k in supplied):
        raise ValueError("choice_layouts must map source question IDs to confirmed layouts")
    manifest = {}
    seen = set()
    elements = list(data["SurveyElements"])
    for index, element in enumerate(elements):
        if element.get("Element") != "SQ":
            continue
        raw = element["Payload"]
        qid = raw.get("QuestionID", element.get("PrimaryAttribute"))
        if qid in seen:
            manifest.pop(qid, None)
            continue
        seen.add(qid)
        if not isinstance(qid, str) or not qid or element.get("PrimaryAttribute") != qid:
            continue
        ids = _missing(raw)
        if not ids:
            continue
        manifest[qid] = {"choice_ids": ids, "randomization": None}
        if qid not in supplied:
            continue
        entry = supplied[qid]
        if (
            not isinstance(entry, dict)
            or set(entry) != {"choice_ids", "randomization"}
            or not isinstance(entry["choice_ids"], list)
            or _ids(entry["choice_ids"]) != ids
        ):
            raise ValueError(
                f"{qid} requires the original ordered choice_ids and a randomization policy"
            )
        policy = entry["randomization"]
        if not _complete(policy, ids, raw):
            raise ValueError(
                f"{qid} needs a complete order with each source choice ID exactly once"
            )
        prior = raw["Randomization"]
        for flag in ("EvenPresentation", "ConsistentScaleReversal"):
            if prior.get(flag) in (True, "true") and policy.get(flag) not in (True, "true"):
                raise ValueError(f"{qid} must preserve {flag}")
        manifest[qid]["randomization"] = deepcopy(policy)
        elements[index] = dict(element, Payload=dict(raw, Randomization=deepcopy(policy)))
    unknown = supplied.keys() - manifest.keys()
    if unknown:
        raise ValueError(f"No unique missing advanced choice layout for {sorted(unknown)}")
    return (dict(data, SurveyElements=elements) if supplied else data), manifest
