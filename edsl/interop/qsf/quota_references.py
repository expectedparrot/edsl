"""Explicitly connect a dangling branch reference to a confirmed existing quota."""

from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
import json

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
