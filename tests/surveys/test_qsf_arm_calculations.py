"""Numeric updates in a balanced experimental arm must follow local responses."""

import json

import pytest
from click.testing import CliRunner

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer


def batch(fid, **fields):
    return dict(Type="EmbeddedData", FlowID=fid, EmbeddedData=[
        dict(Field=key, Type="Custom", Value=value) for key, value in fields.items()
    ])


def decision(index, formula):
    locator = f"q://QID1/SelectableChoice/{index}"
    test = dict(Type="Expression", LogicType="Question", QuestionID="QID1",
                LeftOperand=locator, ChoiceLocator=locator, QuestionIDFromLocator="QID1",
                Operator="Selected")
    return dict(Type="Branch", FlowID=f"FL_branch{index}", BranchLogic={
        "Type": "BooleanExpression", "0": {"Type": "If", "0": test}
    }, Flow=[batch(f"FL_score{index}", score=formula,
                   odds="$e{ 2.718281828 ^ e://Field/score }",
                   probability="$e{ e://Field/odds / (1 + e://Field/odds) }",
                   draw="${rand://int/0:100}", gap="$e{ 100 * e://Field/probability - e://Field/draw }")])


def experiment():
    data = instrument((("1",), ("2",), ("3",)))
    source, feedback, control, _, flow = [e["Payload"] for e in data["SurveyElements"]]
    source.update(QuestionType="MC", Selector="SAVR", ChoiceOrder=[1, 2],
                  Choices={"1": {"Display": "Buy"}, "2": {"Display": "Sell"}},
                  Validation={"Settings": {"Type": "None", "ForceResponse": "ON"}})
    feedback.update(DisplayLogic={"Type": "BooleanExpression", "0": {"Type": "If", "0": dict(
        Type="Expression", LogicType="EmbeddedField", LeftOperand="gap",
        Operator="GreaterThan", RightOperand="0")}})
    first, last, other = flow["Flow"]
    arm = dict(Type="Group", FlowID="FL_task", Flow=[
        first, batch("FL_init", previous="$e{ 1 * .5 }"),
        decision(1, "$e{ 2 * e://Field/previous - 1 }"),
        decision(2, "$e{ -2 * e://Field/previous }"), last,
    ])
    flow["Flow"] = [randomizer([arm, other], SubSet=1, EvenPresentation=True)]
    return data, arm


def test_chain_keeps_branch_decision_and_one_inclusive_draw(tmp_path):
    data, _ = experiment()
    report = import_qsf(data, allocation_scope="test")
    assert {d.feature for d in report.diagnostics} <= {"Validation"}
    survey = Survey.from_dict(report.survey.to_dict())
    init, plan, assignment = report.assignments
    assert assignment["kind"] == "balanced_allocation"
    assert plan["flow_ids"] == ["FL_score1", "FL_score2"]
    assert plan["arm_flow_id"] == "FL_task"
    assert assignment["alternatives"][0]["write_branches"] == ["FL_branch1", "FL_branch2"]
    assert set(plan["fields"].values()) <= set(assignment["alternatives"][0]["questions"])
    assert len([q for q in survey.questions if q.question_type == "random"]) == 1
    for choice, score in [("Buy", 0), ("Sell", -1)]:
        for u, expected in [(0, 0), (.5, 50), (1 - 2**-53, 100)]:
            ctx = {plan["decision"]["question"]: {"answer": choice},
                   plan["draws"]["draw"]["question"]: {"answer": u}}
            for name in [*init["fields"].values(), *plan["fields"].values()]:
                ctx[name] = survey[name].answer_question_directly(ctx)
            assert ctx[plan["fields"]["score"]]["answer"] == score
            assert ctx[plan["fields"]["draw"]]["answer"] == expected
            odds = 2.718281828 ** score
            assert ctx[plan["fields"]["gap"]]["answer"] == pytest.approx(100 * odds / (1 + odds) - expected)
    path = tmp_path / "test.qsf"
    path.write_text(json.dumps(data))
    result = CliRunner().invoke(app, ["surveys", "import-qsf", str(path), "--allocation-scope", "test",
                                      "-o", str(tmp_path / "test.ep")])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["arm_calculations"] == [init, plan]


@pytest.mark.parametrize("case", ["incomplete", "duplicate", "optional", "order", "power", "divide",
                                   "unsafe", "syntax", "outside", "different", "empty"])
def test_unproven_computations_preserve_review(case):
    data, arm = experiment()
    steps = arm["Flow"]
    values = steps[2]["Flow"][0]["EmbeddedData"]
    if case == "incomplete":
        steps.pop(3)
    elif case == "duplicate":
        steps[3]["BranchLogic"] = steps[2]["BranchLogic"]
    elif case == "optional":
        data["SurveyElements"][0]["Payload"]["Validation"]["Settings"]["ForceResponse"] = "OFF"
    elif case == "order":
        steps.insert(3, steps.pop(0))
    elif case == "different":
        values[-1]["Value"] = "$e{ e://Field/draw }"
    elif case == "empty":
        values.clear()
    else:
        values[0]["Value"] = "$e{ " + {
            "power": "20 ^ e://Field/previous", "divide": "1 / (1 - 1)",
            "unsafe": "foo()", "syntax": "3 - 9)", "outside": "e://Field/missing",
        }[case] + " }"
    report = import_qsf(data, allocation_scope="test")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not any(a["kind"] == "arm_calculation" for a in report.assignments)
    if case == "syntax":
        assert any(d.feature == "ArmCalculation" and d.source_id == "FL_score1" for d in report.diagnostics)
