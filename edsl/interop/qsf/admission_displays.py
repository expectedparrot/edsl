"""Bind external exposure for a missing shared display test on a balanced draw."""

from hashlib import sha256
import json

from ...questions import QuestionCompute
from .logic import inactive_question_test
from .questions import make_name


def _missing_question(child):
    logic = child.branch_logic
    if (child.type != "branch" or not isinstance(logic, dict)
            or child.raw.keys() - {"Type", "FlowID", "Description", "Flow", "BranchLogic"}
            or logic.keys() != {"Type", "0"} or logic["Type"] != "BooleanExpression"):
        return None
    row = logic["0"]
    if (not isinstance(row, dict) or row.keys() != {"Type", "0"}
            or row["Type"] != "If" or not isinstance(row["0"], dict)):
        return None
    test = row["0"]
    qid = inactive_question_test(test)
    if (qid and test["Operator"] == "Displayed"
            and test["ChoiceLocator"] == f"q://{qid}/DisplayableQuestion/1"
            and "Conjunction" not in test and "Conjuction" not in test):
        return qid


def admission_display(compiler, node):
    """Record the exact gate. Require a per-respondent Boolean, never a blanket override."""
    if (compiler.scripted or not compiler.closed_inventory or not compiler.plain_draw(node)
            or not isinstance(node.id, str) or not node.id
            or not any(node is n for n in compiler.execution_flow.children)):
        return None
    qid = _missing_question(node.children[0])
    if (not qid or qid in compiler.raw or qid in compiler.duplicate_qids
            or any(_missing_question(child) != qid for child in node.children[1:])
            or any(e.question_id == qid for block in compiler.source.blocks for e in block.elements)):
        return None

    def descendants(step):
        for child in step.children:
            yield child
            yield from descendants(child)

    # The same display may gate a nested draw or a branch within its arms.
    # Bind it once at the outer draw, scoped to the reviewed branch IDs.
    ids = []
    for step in descendants(node):
        if step.type == "branch" and _missing_question(step) == qid:
            ids.append(step.id)
        elif step.branch_logic and f"q://{qid}/" in str(step.branch_logic):
            return None
    if not all(isinstance(i, str) and i for i in ids) or len(set(ids + [node.id])) != len(ids) + 1:
        return None

    all_ids = [compiler.source.flow.id, *(n.id for n in descendants(compiler.source.flow))]
    if any(all_ids.count(key) != 1 for key in ids + [node.id]):
        return None
    column = "qsf_displayed_" + qid
    if column in compiler.scenario_field_names:
        return None
    review = dict(
        source_hash=sha256(json.dumps(compiler.review_source, separators=(",", ":")).encode()).hexdigest(),
        question_id=qid, branch_ids=ids, scenario_field=column, external=None,
    )
    compiler.display_reviews[node.id] = review
    decision = compiler.display_decisions.get(node.id)
    if (not isinstance(decision, dict) or decision.get("external") is not True
            or dict(decision, external=None) != review):
        return None
    review["external"] = True
    compiler.scenario_field_names.add(column)
    name = make_name("qsf_admission_display", node.id, compiler.names)
    pos = len(compiler.items)
    compiler.items.append(QuestionCompute(
        question_name=name,
        question_text="{{ 1 if scenario is defined and scenario[" + repr(column) + "] is true else 0 }}",
    ))
    compiler.field_windows.append((pos, pos))
    compiler.display_checks[node.id] = name
    for branch_id in ids:
        compiler.display_conditions[branch_id, qid] = "{{ " + name + ".answer }} == 1"


def verify_admission_displays(compiler, result):
    result.admission_displays = compiler.display_reviews
    for fid, decision in compiler.display_decisions.items():
        record = result.admission_displays.get(fid)
        plans = [p for p in result.assignments if p.get("kind") == "balanced_allocation" and p["flow_id"] == fid]
        check = compiler.display_checks.get(fid)
        if (not record or record["external"] is not True or record != decision or len(plans) != 1
                or check not in result.survey.question_names):
            raise ValueError(f"Check admission_displays for {fid} against this source and balanced draw")
        if any((key, record["question_id"]) not in compiler.bound_displays for key in record["branch_ids"]):
            raise ValueError(f"Not every branch could use admission_displays at {fid}")
        position = result.survey.question_names.index(plans[0]["question"])
        if not any(r.current_q == position and r.before_rule and check + ".answer" in r.expression
                   for r in result.survey.rule_collection.non_default_rules):
            raise ValueError(f"Could not guard the allocation for admission_displays at {fid}")
        plans[0]["admission_display_check"] = check
