"""Read verified panel selections for qualification exits before the first survey block."""

from collections import Counter
import re

from .logic import boolean_expression, inactive_question_test


def selection_inputs(compiler, root):
    """Return all leading screens together or leave normal branch diagnostics intact."""
    if (not compiler.closed_inventory or compiler.quotas or len(root.children) < 4
            or root.children[0].type != "branch" or root.children[-1].type != "end_survey"):
        return {}
    # Require the panel's paired disqualification and completion routes. An
    # ordinary dangling question reference is not evidence of pre-screening.
    router = "https://app.cloudresearch.com/Router/"
    final = root.children[-1].raw.get("Options") or {}
    if (not isinstance(final, dict) or final.get("SurveyTermination") != "Redirect"
            or final.get("EOSRedirectURL") != router + "End?aid=${e://Field/aid}"):
        return {}
    recipient = root.children[-2]
    if (recipient.type != "embedded_data" or compiler.writer_spellings["aid"] != 1
            or not any(isinstance(e, dict) and e.get("Field") == "aid" and e.get("Type") == "Recipient"
                       for e in recipient.raw.get("EmbeddedData") or [])):
        return {}
    nodes = [compiler.source.flow]
    counts = Counter()
    while nodes:
        node = nodes.pop()
        counts[node.id] += 1
        nodes.extend(node.children)
    reserved = {str(key).casefold() for key in compiler.scenario_field_names}
    reserved.update(compiler.writer_spellings)
    plans = {}

    def test(term, fields):
        operator = term.get("Operator")
        if operator not in ("Selected", "NotSelected"):
            return
        qid = inactive_question_test(dict(term, Operator="Selected"))
        if (not qid or qid in compiler.raw or compiler.question_placements[qid]
                or qid in compiler.duplicate_qids):
            return
        choice = term["ChoiceLocator"].split("/")[-1]
        field = f"entry_{qid}_{choice}"
        if (not re.fullmatch(r"entry_QID[1-9][0-9]{0,19}_[1-9][0-9]{0,19}", field)
                or field.casefold() in reserved):
            return
        fields[field] = (qid, choice)
        return field

    for node in root.children:
        if node.type != "branch":
            if node.type not in ("block", "standard") or node.block_id not in compiler.blocks:
                return {}
            break
        if (not node.id or counts[node.id] != 1 or len(node.children) != 1
                or node.raw.keys() - {"Type", "BranchLogic", "FlowID", "Flow", "Description"}):
            return {}
        end = node.children[0]
        if (not end.id or counts[end.id] != 1 or end.type != "end_survey" or end.children
                or end.raw.get("EndingType") != "Advanced"
                or end.raw.get("Options") != {
                    "Advanced": "true", "SurveyTermination": "Redirect",
                    "EOSRedirectURL": router + "ThankYouNotQualified",
                }):
            return {}
        fields = {}
        if not boolean_expression(node.branch_logic, lambda term: test(term, fields)):
            return {}
        plans[node.id] = (node, fields)
    return plans


def bind_selections(compiler, root):
    from ...questions import QuestionCompute
    from .questions import make_name

    checks = {}
    questions = {}
    for flow_id, (node, fields) in selection_inputs(compiler, root).items():
        for field in fields:
            if field in questions:
                continue
            name = make_name("qsf_" + field, flow_id, compiler.names)
            questions[field] = name
            compiler.scenario_field_names.add(field)
            compiler.items.append(QuestionCompute(
                question_name=name,
                question_text=(
                    "{% set v = (scenario | default({}))[" + repr(field) + "] %}"
                    "{{ 1 if v is true else (0 if v is false else -1) }}"
                ),
            ))
            compiler.allocation_gates.append((name, "{{ " + name + ".answer }} < 0"))

        def predicate(term):
            field = "entry_" + term["QuestionID"] + "_" + term["ChoiceLocator"].split("/")[-1]
            value = 1 if term["Operator"] == "Selected" else 0
            return "{{ " + questions[field] + ".answer }} == " + str(value)

        checks[flow_id] = boolean_expression(node.branch_logic, predicate)
        compiler.assignments.append(dict(
            kind="entry_selection_input", flow_id=flow_id, exit_flow_id=node.children[0].id,
            fields={key: questions[key] for key in fields},
            choices={key: dict(qid=qid, choice_id=choice) for key, (qid, choice) in fields.items()},
        ))
        compiler.report(flow_id, "EntrySelection",
                        "Qualification refers to missing questions before the first block. "
                        "Verify the panel mapping and provide each selection as a trusted Boolean.")
    return checks, list(questions)
