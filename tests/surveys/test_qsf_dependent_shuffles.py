"""Answer dependencies on opposite sides of complete QSF shuffles."""

import json

import pytest
from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer, set_options
from tests.surveys.test_qsf_stratified_allocation import branch


def choice(q):
    q.update(QuestionType="MC", Selector="SAVR", ChoiceOrder=[1, 2],
             Choices={"1": {"Display": "Blue"}, "2": {"Display": "Red"}},
             Validation={"Settings": {"ForceResponse": "ON"}})


def dependent(alert=False, omitted=False):
    data = instrument([["1", "2", "3"], ["checkpoint"], ["follow"], ["finish"]])
    elements = data["SurveyElements"]
    block = elements[-2]["Payload"][0]
    first, last = elements[0]["Payload"], elements[2]["Payload"]
    choice(first)
    pool = ["1", "2"] if alert else ["2", "3"]
    layout = set_options(data, pool)["Randomization"]["Advanced"]
    layout["QuestionsPerPage"] = 0
    if alert:
        logic = branch("QID1", 1, [], "FL_test")["BranchLogic"]
        logic["0"]["0"]["Operator"] = "NotSelected"
        last.update(QuestionType="DB", Selector="TB", QuestionText="Check ${q://QID1/QuestionText}", DisplayLogic=logic)
        if not omitted:
            layout["FixedOrder"].append("QID3")
    else:
        first["Choices"]["2"]["TextEntry"] = "true"
        last.update(QuestionText="Why ${q://QID1/ChoiceGroup/SelectedChoicesTextEntry}?")
        layout["FixedOrder"].insert(0, "QID1")
    block["BlockElements"].insert(2 if alert else 1, {"Type": "Page Break"})
    return data


@pytest.mark.parametrize("alert,omitted", [(True, False), (True, True), (False, False)])
def test_submitted_page_never_shuffles_across_its_reader(alert, omitted):
    data = dependent(alert, omitted)
    report = import_qsf(data)
    assert not [d for d in report.diagnostics if d.feature in ("Page", "DisplayLogic", "RandomizeQuestions")]
    plan, = [a for a in report.assignments if a.get("dependent_pages")]
    assert bool(plan["dependent_pages"].get("appended_message")) == omitted
    survey = Survey.from_dict(json.loads(json.dumps(report.survey.to_dict())))
    (source, other, target) = survey.question_names[:3]
    if not alert:
        assert source + ".answer" in survey[target].question_text
    assert plan["slot_pages"] == ([[source, other], [target]] if alert else [[source], [other, target]])
    orders = {tuple(survey.draw_question_plan(order_seed=i)["order"][:3]) for i in range(16)}
    swapped = (other, source, target) if alert else (source, target, other)
    assert orders == {(source, other, target), swapped}


@pytest.mark.parametrize("bad", ["no_break", "unrelated", "wrong_alert", "crossing"])
def test_no_recovery_without_evidence(bad):
    data = dependent(True, True)
    elements = data["SurveyElements"]
    block = elements[-2]["Payload"][0]
    if bad == "no_break":
        block["BlockElements"].pop(2)
    elif bad == "unrelated":
        elements[2]["Payload"]["QuestionText"] = "A different prompt"
    elif bad == "wrong_alert":
        elements[2]["Payload"]["DisplayLogic"]["0"]["0"]["QuestionID"] = "QID2"
    else:
        block["BlockElements"].insert(1, block["BlockElements"].pop(2))
    report = import_qsf(data)
    assert not any(a.get("dependent_pages") for a in report.assignments)
    assert any(d.feature == "RandomizeQuestions" for d in report.diagnostics)


def repeated():
    data = dependent(True)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    block, checkpoint, follow, finish = flow
    draws, routes = [], []
    for index, code in enumerate(["A", "B"]):
        draws.append({"Type": "EmbeddedData", "FlowID": f"FL_data{index}", "EmbeddedData": [
            {"Field": "route", "Type": "Custom", "Value": code}
        ]})
        visit = dict(block, FlowID=f"FL_visit{index}")
        arm = branch("QID1", 1, [visit], f"FL_arm{index}")
        arm["BranchLogic"]["0"]["0"] = dict(Type="Expression", LogicType="EmbeddedField",
                                            LeftOperand="route", Operator="EqualTo", RightOperand=code)
        routes.append(arm)
    gate = branch("QID1", 1, [follow], "FL_exit")
    gate["BranchLogic"]["0"]["0"]["Operator"] = "NotSelected"
    flow[:] = [randomizer(draws, SubSet=1, EvenPresentation=True), *routes, checkpoint, gate, finish]
    return data


def test_repeated_question_uses_only_current_route_after_edit():
    report = import_qsf(repeated(), allocation_scope="test")
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    name = next(p["fields"]["route"] for p in report.assignments if "route" in p.get("fields", {}))
    sources = [r["edsl_names"][0] for r in report.questions if r["qid"] == "QID1"]
    for code, expected in [("A", "finish"), ("B", "follow")]:
        answers = {name: code, sources[0]: "Blue", sources[1]: "Red", "checkpoint": "ok"}
        assert survey.next_question("checkpoint", answers).question_name == expected


@pytest.mark.parametrize("case", ["overlap", "gap"])
def test_repeated_negative_requires_exactly_one_visit(case):
    data = repeated()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if case == "overlap":
        flow[2]["BranchLogic"]["0"]["0"]["RightOperand"] = "A"
    else:
        flow[0]["Flow"].append({"Type": "EmbeddedData", "FlowID": "FL_gap", "EmbeddedData": [
            {"Field": "route", "Type": "Custom", "Value": "C"}
        ]})
    result = import_qsf(data, allocation_scope="test")
    assert any(d.feature == "BranchLogic" and d.source_id == "FL_exit" for d in result.diagnostics)


def test_cli_reports_inferred_message(tmp_path):
    from tests.test_cli_qsf import invoke

    source = tmp_path / "shuffle.qsf"
    source.write_text(json.dumps(dependent(True, True)))
    result, envelope = invoke(source, tmp_path / "shuffle.ep")
    assert result.exit_code == 0, result.output
    rule, = envelope["data"]["dependent_shuffles"]
    assert rule["display_source"] == "QID1"
    assert rule["after"] == ["QID3"]
    assert rule["appended_message"]
