"""Bind unlisted automatic counters only when the caller confirms group membership."""

from copy import deepcopy

from .quotas import _definitions


def _unlisted(elements):
    groups = [e for e in elements if e.get("Element") == "QG"]
    if len(groups) != 1 or not isinstance(groups[0].get("Payload"), dict):
        return {}
    group = groups[0]["Payload"]
    gid = group.get("ID")
    listed = group.get("Quotas")
    if (not isinstance(gid, str) or not gid or gid != groups[0].get("PrimaryAttribute")
            or group.get("MultipleMatch") != "PlaceInAll"
            or not isinstance(listed, list) or not listed or not all(isinstance(k, str) for k in listed)
            or len(set(listed)) != len(listed)):
        return {}
    counters = [e for e in elements if e.get("Element") != "QG"]
    definitions = _definitions(counters, "EndCurrentSurvey")
    if not definitions or not set(listed) < definitions.keys():
        return {}
    return {
        key: dict(group_id=gid, limit=counter["Occurrences"], include=None)
        for key, counter in definitions.items() if key not in listed
    }


def bind_quota_membership(data, decisions):
    """Return a working copy while retaining the original QSF in the import result."""
    elements = data["SurveyElements"]
    missing = _unlisted(elements)
    if decisions is None:
        return data, missing
    if not missing or not isinstance(decisions, dict) or decisions.keys() != missing.keys():
        raise ValueError("Confirm every unlisted quota ID and no other IDs")
    excluded = set()
    for key, original in missing.items():
        choice = decisions[key]
        if (not isinstance(choice, dict) or choice.keys() != original.keys()
                or choice["group_id"] != original["group_id"] or type(choice["limit"]) is not int
                or choice["limit"] != original["limit"] or type(choice["include"]) is not bool):
            raise ValueError(f"Keep the group_id and limit for {key} and confirm include as a boolean")
        if not choice["include"]:
            if any(key in str(e) for e in elements
                   if e.get("Element") != "QO" or e.get("PrimaryAttribute") != key):
                raise ValueError(f"Cannot exclude referenced quota {key}")
            excluded.add(key)
    revised = deepcopy(data)
    revised["SurveyElements"] = [
        e for e in revised["SurveyElements"]
        if e.get("Element") != "QO" or e.get("PrimaryAttribute") not in excluded
    ]
    group = next(e["Payload"] for e in revised["SurveyElements"] if e["Element"] == "QG")
    group["Quotas"].extend(key for key in missing if key not in excluded)
    if not _definitions(revised["SurveyElements"], "EndCurrentSurvey"):
        raise ValueError("Cannot confirm membership in this quota group")
    return revised, deepcopy(decisions)
