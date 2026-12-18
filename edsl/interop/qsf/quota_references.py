"""Resolve missing quota references through explicit decisions or a panel completion gate."""

from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
import json
import re

from .quotas import _definitions


def _branches(node):
    if not isinstance(node, dict):
        return
    logic = node.get("BranchLogic")
    if node.get("Type") == "Branch" and isinstance(logic, dict):
        for group in logic.values():
            if not isinstance(group, dict):
                continue
            for test in group.values():
                if isinstance(test, dict) and test.get("LogicType") == "Quota":
                    yield node.get("FlowID"), test
    children = node.get("Flow")
    if not isinstance(children, list):
        return
    for child in children:
        yield from _branches(child)


def bind_quota_references(data, decisions):
    """Require an exact copy of the review context plus the selected target."""
    elements = data["SurveyElements"]
    if decisions is None and not any(e.get("Element") == "QO" for e in elements):
        return data, {}
    definitions = (
        _definitions(elements, "EndCurrentSurvey", include_branch_counters=True) or {}
    )
    limits = {
        key: d["Occurrences"]
        for key, d in definitions.items()
        if d["QuotaAction"] == "ForBranching"
    }
    roots = [e["Payload"] for e in elements if e.get("Element") == "FL"]
    missing = defaultdict(list)
    if limits and len(roots) == 1:
        for flow_id, test in _branches(roots[0]):
            key = test.get("QuotaID")
            if isinstance(key, str) and key and key not in definitions:
                missing[key].append((flow_id, test))
    if not missing and decisions is None:
        return data, {}

    # Tie confirmation to this source. Even when IDs and limits remain
    # unchanged the author may have edited a qualification rule.
    version = sha256(json.dumps(data, separators=(",", ":")).encode()).hexdigest()
    review = {}
    for key, readers in missing.items():
        if all(
            isinstance(flow_id, str)
            and flow_id
            and test.get("Type") == "Expression"
            and test.get("QuotaType", "Simple") == "Simple"
            and "SubQuotaID" not in test
            and test.get("Operator") in ("QuotaMet", "QuotaNotMet")
            and test.get("LeftOperand") == f"qo://{key}/{test['Operator']}"
            for flow_id, test in readers
        ):
            review[key] = dict(
                source_hash=version,
                flow_ids=[flow_id for flow_id, _ in readers],
                counter_limits=dict(limits),
                replacement_id=None,
            )
    if decisions is None:
        return data, review
    if (
        not review
        or not isinstance(decisions, dict)
        or decisions.keys() != review.keys()
    ):
        raise ValueError("Confirm each missing branch quota and no other IDs")
    for key, entry in review.items():
        decision = decisions[key]
        target = decision.get("replacement_id") if isinstance(decision, dict) else None
        if (
            not isinstance(target, str)
            or target not in limits
            or dict(decision, replacement_id=None) != entry
        ):
            raise ValueError(
                f"Keep the quota reference details for {key} and confirm a listed replacement_id"
            )
    revised = deepcopy(data)
    root = next(
        e["Payload"] for e in revised["SurveyElements"] if e.get("Element") == "FL"
    )
    for _, test in _branches(root):
        key = test.get("QuotaID")
        if isinstance(key, str) and key in decisions:
            target = decisions[key]["replacement_id"]
            test["QuotaID"] = target
            test["LeftOperand"] = f"qo://{target}/{test['Operator']}"
    return revised, deepcopy(decisions)


def _single_test(logic):
    if (not isinstance(logic, dict) or set(logic) != {"0", "Type"}
            or logic["Type"] != "BooleanExpression"):
        return {}
    group = logic["0"]
    if (not isinstance(group, dict) or set(group) != {"0", "Type"}
            or group["Type"] != "If" or not isinstance(group["0"], dict)):
        return {}
    return group["0"]


def _markers(node):
    if node.get("Type") != "EmbeddedData" or not isinstance(node.get("EmbeddedData"), list):
        return {}
    values = {}
    for field in node["EmbeddedData"]:
        if not isinstance(field, dict) or not isinstance(field.get("Field"), str):
            return {}
        key = field["Field"]
        if key.casefold() not in ("gc", "term"):
            continue
        if (field.get("Type") != "Custom" or key != key.casefold()
                or key in values or not isinstance(field.get("Value"), str)):
            return {}
        values[key] = field["Value"]
    return values


def _completion_counter(counter):
    test = _single_test(counter.get("Logic"))
    return (
        test.get("Type") == "Expression"
        and test.get("LogicType") == "EmbeddedField"
        and test.get("LeftOperand") == "gc"
        and test.get("Operator") == "EqualTo"
        and test.get("RightOperand") == "1"
        and not test.keys() - {
            "Type", "LogicType", "Description", "LeftOperand", "Operator", "RightOperand"
        }
    )


def infer_overall_quota(data, references):
    """Recognize a panel's overall entry gate from its distinct exit codes.

    An early quota rejection writes gc=3 without counting. Only the final
    completion writes gc=1. Require one exact counter for that completion,
    never a segment, a number parsed from a name, or a new inferred limit.
    """
    if len(references) != 1:
        return {}
    missing, entry = next(iter(references.items()))
    elements = data["SurveyElements"]
    root, = [e["Payload"] for e in elements if e.get("Element") == "FL"]
    flow = root.get("Flow")
    if (not isinstance(flow, list) or len(flow) < 5
            or not all(isinstance(n, dict) for n in flow)
            or sum(e.get("Element") == "QG" for e in elements) != 1
            or flow[0].get("Type") != "EmbeddedData"
            or flow[1].get("Type") != "Branch"
            or entry["flow_ids"] != [flow[1].get("FlowID")]
            or flow[-1].get("Type") != "EndSurvey"
            or _markers(flow[-2]) != {"gc": "1"}):
        return {}
    branch = flow[1]
    test = _single_test(branch.get("BranchLogic"))
    name = test.get("QuotaName")
    if (not re.fullmatch(r"QO_[a-zA-Z0-9_]+", missing)
            or test.get("QuotaID") != missing or test.get("Operator") != "QuotaMet"
            or not isinstance(name, str)
            or not re.fullmatch(r"overall(?:[ _]+(?:quota|completes|[0-9]+n?|\([0-9]+n?\)))?",
                                name.strip(), flags=re.IGNORECASE)
            or test.keys() - {"Type", "LogicType", "Description", "QuotaID", "QuotaName",
                               "QuotaType", "Operator", "LeftOperand"}
            or len(re.findall(r"(?<!\w)" + re.escape(missing) + r"(?!\w)", json.dumps(data))) != 2):
        return {}
    exits = branch.get("Flow")
    if (not isinstance(exits, list) or len(exits) != 2
            or not all(isinstance(n, dict) for n in exits)
            or exits[1].get("Type") != "EndSurvey"):
        return {}
    markers = _markers(exits[0])
    reason = markers.get("term", "").casefold().replace("_", "").replace(" ", "")
    if markers.get("gc") != "3" or reason not in (
        "overallquotafull", "overallquotamet", "quotafull", "overallmet", "overall",
    ):
        return {}

    if not _only_final_completion(flow):
        return {}

    candidates = [
        e["PrimaryAttribute"] for e in elements
        if e.get("Element") == "QO" and _completion_counter(e["Payload"])
    ]
    if len(candidates) != 1 or entry["counter_limits"].get(candidates[0], 0) <= 0:
        return {}
    target = candidates[0]
    return {missing: dict(
        flow_id=branch["FlowID"], counter_id=target, limit=entry["counter_limits"][target],
        completion_id=flow[-2]["FlowID"], exit_id=exits[1]["FlowID"],
    )}


def _only_final_completion(flow):
    """Other exits must exclude counts and no other node may write gc=1."""
    pending = list(flow)
    ids = set()
    while pending:
        node = pending.pop()
        if not isinstance(node, dict) or node.get("Type") not in (
            "Standard", "Block", "BlockRandomizer", "Branch", "EmbeddedData", "EndSurvey",
        ):
            return False
        key = node.get("FlowID")
        if not isinstance(key, str) or not key or key in ids:
            return False
        ids.add(key)
        children = node.get("Flow", [])
        if not isinstance(children, list):
            return False
        pending.extend(children)
        if node["Type"] == "EndSurvey":
            options = node.get("Options", {})
            if not isinstance(options, dict):
                return False
            if node is flow[-1]:
                if (options.get("CountQuotas", "Yes") != "Yes"
                        or options.get("IgnoreResponse") not in (None, "", "No")
                        or options.get("ResponseFlag") not in (None, "Complete")):
                    return False
            elif options.get("CountQuotas") != "No":
                return False
        if node["Type"] == "EmbeddedData" and node is not flow[-2]:
            fields = node.get("EmbeddedData")
            if not isinstance(fields, list):
                return False
            for field in fields:
                if not isinstance(field, dict):
                    return False
                if str(field.get("Field", "")).casefold() == "gc" and (
                    field.get("Type") != "Custom" or field.get("Value") not in ("2", "3", "4")
                ):
                    return False
    return True
