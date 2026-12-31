"""A later copy of the same follow-up must never borrow another arm's answer."""

import json

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer


def logic(first, second=None):
    group = {"Type": "If", "0": dict(first, Type="Expression")}
    if second:
        group["1"] = dict(second, Type="Expression", Conjunction="Or")
    return {"Type": "BooleanExpression", "0": group}


def selected(qid, choice):
    path = f"q://{qid}/SelectableChoice/{choice}"
    return dict(LogicType="Question", QuestionID=qid, QuestionIDFromLocator=qid,
                Operator="Selected", ChoiceLocator=path, LeftOperand=path)


def example():
    data = instrument([["0"], ["1"], ["2"], ["3", "4"], ["5", "6"]])
    *questions, _, root = data["SurveyElements"]
    for i, raw in enumerate(questions):
        raw["Payload"]["DataExportTag"] = f"item{i}"
    for i in (1, 2):
        questions[i]["Payload"].update(
            QuestionType="MC", Selector="SAHR",
            Choices={"1": {"Display": "Stop"}, "2": {"Display": "Continue"}},
            ChoiceOrder=["1", "2"],
        )
    questions[3]["Payload"].update(QuestionType="DB", Selector="TB")
    for i in (3, 4):
        questions[i]["Payload"]["DisplayLogic"] = logic(
            selected("QID1", i-2), selected("QID2", i-2)
        )
    questions[6]["Payload"].update(
        QuestionType="Meta", Selector="Browser", Configuration={},
        Choices={"1": {"Display": "Browser"}},
    )
    flow = root["Payload"]["Flow"]
    alternatives = [
        dict(Type="EmbeddedData", FlowID=f"set{i}",
             EmbeddedData=[dict(Field="arm", Type="Custom", Value=v)])
        for i, v in enumerate(("tea", "coffee"))
    ]
    draw = randomizer(alternatives, SubSet=1, EvenPresentation=True)
    arms = []
    for i, v in enumerate(("tea", "coffee")):
        steps = [flow[i+1], dict(flow[3], FlowID=f"visit{i}")]
        if i == 0:
            steps.append(dict(
                Type="Branch", FlowID="exit", BranchLogic=logic(dict(
                    LogicType="Question", Operator="Displayed", QuestionID="QID3",
                    QuestionIDFromLocator="QID3", ChoiceLocator="q://QID3/DisplayableQuestion/1",
                    LeftOperand="q://QID3/QuestionDisplayed",
                )),
                Flow=[dict(flow[4], FlowID="early"), dict(Type="EndSurvey", FlowID="stop")],
            ))
        arms.append(dict(
            Type="Branch", FlowID=f"arm{i}", Flow=steps, BranchLogic=logic(dict(
                LogicType="EmbeddedField", LeftOperand="arm", Operator="EqualTo", RightOperand=v,
            )),
        ))
    flow[:] = [flow[0], draw, *arms, flow[4], dict(Type="EndSurvey", FlowID="done")]
    return data


def test_exclusive_followups_and_terminal_pages(tmp_path):
    r = import_qsf(example(), allocation_scope="test")
    bindings = [a for a in r.assignments if a["kind"] == "branch_followup"]
    assert [(a["flow_id"], a["source_question"], a["choice_id"]) for a in bindings] == [
        ("visit0", "item1", "1"), ("visit0", "item1", "2"),
        ("visit1", "item2", "1"), ("visit1", "item2", "2"),
    ]
    assert [a["end_flow_id"] for a in r.browser_metadata] == ["stop", "done"]
    assert {a["capture"]["shared_across_pages"] for a in r.browser_metadata} == {True}
    assert len({a["capture"]["page"] for a in r.browser_metadata}) == 2
    survey = Survey.from_dict(r.survey.to_dict())
    for rule in survey.rule_collection:
        if "item1." in rule.expression:
            assert "item2." not in rule.expression
    early, = [end for end in r.flow_endings if end["flow_id"] == "stop"]
    assert "item1." in early["skip_if"] and "item2." not in early["skip_if"]


@pytest.mark.parametrize("case", ["locator", "negation", "overlap", "write", "and", "choice"])
def test_ambiguous_partition_does_not_specialize(case):
    data = example()
    group = data["SurveyElements"][3]["Payload"]["DisplayLogic"]["0"]
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if case == "locator":
        group["1"]["QuestionIDFromLocator"] = "QID1"
    elif case == "negation":
        group["1"]["Operator"] = "NotSelected"
    elif case == "overlap":
        flow[3]["BranchLogic"]["0"]["0"]["RightOperand"] = "tea"
    elif case == "write":
        flow.insert(3, dict(Type="EmbeddedData", FlowID="overwrite",
                            EmbeddedData=[dict(Field="arm", Type="Custom", Value="coffee")]))
    elif case == "and":
        group["1"]["Conjunction"] = "And"
    else:
        group["1"].update(selected("QID2", 9))
    report = import_qsf(data, allocation_scope="test")
    assert not any(a["kind"] == "branch_followup" and a["qid"] == "QID3" for a in report.assignments)


def test_no_sharing_if_another_visit_is_possible():
    data = example()
    data["SurveyElements"][-1]["Payload"]["Flow"][2]["Flow"][2]["Flow"].pop()
    r = import_qsf(data, allocation_scope="test")
    assert len(r.browser_metadata) == 2
    assert all("reason" in a and "capture" not in a for a in r.browser_metadata)


def test_cli_receipts(tmp_path):
    source, report = tmp_path / "input.qsf", tmp_path / "report.json"
    source.write_text(json.dumps(example()))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(source), "--allocation-scope", "test",
        "--output", str(tmp_path / "output.ep"), "--report", str(report),
    ])
    assert result.exit_code == 0, result.output
    records = json.loads(result.stdout)["data"]["branch_followups"]
    assert len(records) == 4 and records == json.loads(report.read_text())["branch_followups"]
