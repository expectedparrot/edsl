"""A copied branch can retain the question IDs from its mutually exclusive sibling."""

from copy import deepcopy
import json
from itertools import product

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument
from tests.test_cli_qsf import invoke


def story():
    data = instrument([["gate"], ["local"], ["result"], ["other"], ["paired"]])
    elements = data["SurveyElements"]
    for i, number in [(0, "1"), (1, "2"), (3, "3")]:
        q = elements[i]["Payload"]
        q["QuestionID"] = elements[i]["PrimaryAttribute"] = "QID" + number
        elements[-2]["Payload"][i]["BlockElements"][0]["QuestionID"] = q["QuestionID"]
        q.update(QuestionType="MC", Selector="SAVR", SubSelector="TX", ChoiceOrder=[2, 1],
                 Choices={"1": {"Display": "Yes " + number}, "2": {"Display": "No " + number}})
    elements[1]["Payload"]["DataExportTag"] = "decision_A"
    elements[3]["Payload"]["DataExportTag"] = "decision_B"

    def branch(name, number, cid, *children):
        key = "QID" + number
        url = f"q://{key}/SelectableChoice/{cid}"
        term = dict(LogicType="Question", QuestionID=key, QuestionIDFromLocator=key,
                    Type="Expression", Operator="Selected", LeftOperand=url, ChoiceLocator=url)
        logic = {"Type": "BooleanExpression", "0": {"Type": "If", "0": term}}
        return dict(Type="Branch", FlowID=name, BranchLogic=logic, Flow=list(children))

    flow = elements[-1]["Payload"]["Flow"]
    first = branch("first_test", "2", 1, flow[2])
    term = first["BranchLogic"]["0"]["0"]
    term.update(QuestionID="QID3", QuestionIDFromLocator="QID3")
    second = branch("second_test", "3", 1, flow[4])
    flow[1:] = [branch("left", "1", 1, flow[1], first), branch("right", "1", 2, flow[3], second)]
    return data, flow, term


def test_local_operand_and_independent_control_after_reload(tmp_path):
    doc, _, _ = story()
    original = deepcopy(doc)
    report = import_qsf(doc)
    assert doc == original
    assert report.source.flow.children[1].children[1].branch_logic["0"]["0"]["QuestionID"] == "QID3"
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    assert any(d.feature == "PairedBranchOperand" for d in report.diagnostics)
    entry, = [a for a in report.assignments if a.get("kind") == "paired_branch_operand"]
    assert entry["qid"] == "QID2" and entry["copied_qid"] == "QID3"
    path = tmp_path / "story.qsf"
    path.write_text(json.dumps(doc))
    _, payload = invoke(path, tmp_path / "draft.ep")
    assert payload["data"]["paired_branch_operands"] == [entry]
    survey = Survey.from_dict(report.survey.to_dict())
    for gate, local, other in product(("Yes 1", "No 1"), ("Yes 2", "No 2", None), ("Yes 3", "No 3", None)):
        answers = {"gate.answer": gate, "decision_A.answer": local, "decision_B.answer": other}
        for name, visible in (("result", gate == "Yes 1" and local == "Yes 2"),
                              ("paired", gate == "No 1" and other == "Yes 3")):
            assert survey.rule_collection.skip_question_before_running(
                survey.question_names.index(name), answers
            ) == (not visible)


@pytest.mark.parametrize("change", [
    "locator", "id", "loop", "negative", "gate", "same_arm", "other_option", "third_choice",
    "duplicate", "shuffle", "different_tag", "placement", "different_shape", "script", "hidden", "double_gate", "extra_condition",
])
def test_unconfirmed_conflicts_remain_untranslated(change):
    doc, flow, term = story()
    bank = doc["SurveyElements"]
    peer = flow[2]["Flow"][1]
    if change == "locator":
        term["ChoiceLocator"] = "q://QID3/SelectableChoice/1"
    elif change == "id":
        term["QuestionIDFromLocator"] = "QID2"
    elif change == "loop":
        term["QuestionIsInLoop"] = "yes"
    elif change == "negative":
        term["Operator"] = "NotSelected"
    elif change == "gate":
        bank[0]["Payload"]["Selector"] = "MAVR"
    elif change == "same_arm":
        flow[2]["BranchLogic"] = deepcopy(flow[1]["BranchLogic"])
    elif change == "other_option":
        peer["BranchLogic"]["0"]["0"].update(
            ChoiceLocator="q://QID3/SelectableChoice/2", LeftOperand="q://QID3/SelectableChoice/2"
        )
    elif change == "third_choice":
        bank[3]["Payload"]["Choices"]["3"] = {"Display": "Maybe"}
        bank[3]["Payload"]["ChoiceOrder"].append(3)
    elif change == "duplicate":
        peer["FlowID"] = "first_test"
    elif change == "hidden":
        bank[3]["Payload"]["DataVisibility"] = {"Hidden": True}
    elif change == "double_gate":
        flow[2]["FlowID"] = flow[1]["FlowID"]
    elif change == "extra_condition":
        peer["BranchLogic"]["0"]["1"] = dict(peer["BranchLogic"]["0"]["0"], Conjuction="And")
    elif change == "shuffle":
        bank[3]["Payload"]["Randomization"] = {"Type": "All"}
    elif change == "different_tag":
        bank[3]["Payload"]["DataExportTag"] = "different_B"
    elif change == "placement":
        flow[2]["Flow"].reverse()
    elif change == "different_shape":
        peer["Flow"].append(dict(Type="EndSurvey", FlowID="extra"))
    else:
        bank[0]["Payload"]["QuestionJS"] = "custom()"
    report = import_qsf(doc)
    assert not any(a.get("kind") == "paired_branch_operand" for a in report.assignments)
    assert any(d.feature == "BranchLogic" and d.source_id == "first_test" for d in report.diagnostics)
