"""Account for an external contact lookup reached at the end of a branch."""

from dataclasses import dataclass
import re

from ...surveys.qsf_parser import FlowNode
from .treatment import (
    BRANCH_PIPE, _panel_settings, initial_literals, recipient_inputs, recipient_label, writer_counts,
)
from .treatment_prompts import _panel_fragment


@dataclass
class ConditionalPanel:
    gate: FlowNode
    branch_id: str
    prior: tuple
    inputs: set
    recipients: dict
    writes: dict
    targets: set


def conditional_panel(compiler, root):
    """Require an ordered body and independent sets of incoming and local fields.

    The outer branch may allocate treatments before the gate. Only a trusted
    provider can produce the verification result and contact replacements.
    """
    panels = [(i, b, n) for i, b in enumerate(root.children) if b.type == "branch"
              for n in b.children if n.type == "authenticator"]
    if len(panels) != 1:
        return None
    index, branch, gate = panels[0]
    raw = gate.raw
    if (
        not branch.id or branch.children[-1] is not gate or not branch.branch_logic
        or not gate.children or not _panel_settings(gate, external_retake=True)
        or raw.get("AutoAuthenticator") or raw.get("FilterDataFields")
        or not isinstance(raw.get("SSOOptions", {}), dict)
        or raw.get("SSOOptions", {}).get("respondentMap")
        or raw.get("SSOOptions", {}).get("UseSSO") not in (None, "", "No")
    ):
        return None
    fields = raw.get("FieldData")
    if not isinstance(fields, dict) or fields.get("Type") != "BooleanExpression":
        return None
    group = fields.get("0")
    test = group.get("0") if isinstance(group, dict) else None
    if (
        set(fields) != {"0", "Type"} or not isinstance(group, dict)
        or set(group) != {"0", "Type"} or group.get("Type") != "If"
        or not isinstance(test, dict) or test.get("Type") != "Expression"
        or test.get("LogicType") != "EmbeddedField"
        or test.keys() - {"Type", "LogicType", "PanelField", "fieldLabel", "Description"}
        or not isinstance(test.get("PanelField"), str) or not test["PanelField"].strip()
    ):
        return None
    prior = tuple(k for step in root.children[:index] for k in recipient_inputs(step))
    if not prior or any(compiler.writer_spellings[k.casefold()] != 1 for k in prior):
        return None
    counts = writer_counts(gate)
    if any(compiler.writer_spellings[k.casefold()] != count or not recipient_label(k)
           for k, count in counts.items()):
        return None
    plan = ConditionalPanel(gate, branch.id, prior, set(), {}, {}, set(counts))
    pending = list(gate.children)
    while pending:
        step = pending.pop()
        if not step.id:
            return None
        if step.type == "branch":
            if not step.branch_logic or step.raw.keys() - {
                "Type", "FlowID", "BranchLogic", "Flow", "Description"
            }:
                return None
            pending.extend(step.children)
        elif step.type in ("block", "standard", "end_survey") and not step.children:
            continue
        elif step.type == "embedded_data" and _capture(compiler, plan, step):
            continue
        else:
            return None
    return plan


def _capture(compiler, plan, step):
    recipients = list(recipient_inputs(step))
    if recipients:
        if len(set(recipients)) != len(step.raw["EmbeddedData"]):
            return False
        plan.recipients[id(step)] = recipients
        return True
    row = initial_literals(step, branch=True, allow_label=lambda *_: True)
    if (
        not row or len(row) != len(step.raw["EmbeddedData"])
        or not compiler.supports_positioned_literal(step)
    ):
        return False
    for key, value in row.items():
        if "<" in value:
            fragment = _panel_fragment(value)
            if not fragment or fragment[0].css:
                return False
            row[key] = fragment[0].text
        elif value in ("&nbsp", "&nbsp;"):
            row[key] = "\u00a0"
        for pipe in BRANCH_PIPE.finditer(row[key]):
            source = pipe[2]
            if not source or source in row:
                return False
            if source in plan.prior:
                plan.inputs.add(source)
            elif source not in plan.targets:
                return False
        if re.search(r"[{}]", BRANCH_PIPE.sub("", row[key])):
            return False
    plan.writes[id(step)] = row
    return True
