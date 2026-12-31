"""Review unlisted automatic counters and bind decisions on a working copy."""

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


def infer_unlisted_duplicate(data, missing):
    """Propose the explicit panel roster when one unused default repeats a listed test.

    This is evidence about the intended design, not a rule about Qualtrics
    execution. Keep the decision unset and retain the original in the report.
    """
    if len(missing) != 1:
        return {}
    elements = data["SurveyElements"]
    key, = missing
    definitions = _definitions([e for e in elements if e.get("Element") != "QG"], "EndCurrentSurvey")
    if not definitions or key not in definitions:
        return {}
    extra = definitions.pop(key)
    if (extra.get("Name") != "New Quota" or extra.get("Occurrences") != 100
            or extra.get("Count") is not None or extra.get("OverQuotaAction") is not None
            or extra.get("EndSurveyOptions") != dict(
                EndingType="Default", ResponseFlag="QuotaMet", SurveyTermination="DefaultMessage"
            )):
        return {}
    if any(e.get("Element") == "SQ" and isinstance(e.get("Payload"), dict)
           and e["Payload"].get("QuestionJS") for e in elements):
        return {}
    if any(key in str(e) for e in elements if e.get("Payload") is not extra):
        return {}
    if not _definitions([e for e in elements if e.get("Payload") is not extra], "EndCurrentSurvey"):
        return {}
    group = next(e["Payload"] for e in elements if e.get("Element") == "QG")
    if group.get("Selected") is not True or len(definitions) < 2:
        return {}
    endpoint = None
    matched = []
    for counter_id, q in definitions.items():
        name = q.get("Name")
        options = q.get("EndSurveyOptions")
        if (not isinstance(name, str) or not name.strip() or name.strip() == "New Quota"
                or q.get("OverQuotaAction") is not None or q["Occurrences"] <= 0
                or not isinstance(options, dict)):
            return {}
        url = options.get("EOSRedirectURL")
        if (not isinstance(url, str) or not url.strip().startswith("https://")
                or endpoint is not None and url != endpoint):
            return {}
        endpoint = url
        if {k: v for k, v in options.items() if (k, v) != ("ResponseSummary", "")} != dict(
            EndingType="Advanced", SurveyTermination="Redirect", ResponseFlag="QuotaMet",
            EOSRedirectURL=url, CountQuotas="No",
        ):
            return {}
        if q["Logic"] == extra["Logic"]:
            matched.append(counter_id)
    if len(matched) != 1 or not extra["Logic"]:
        return {}
    peer, = matched
    return {key: dict(
        group_id=group["ID"], include=False, limit=extra["Occurrences"],
        listed_id=peer, listed_limit=definitions[peer]["Occurrences"],
    )}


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
