"""Numeric updates in a balanced experimental arm must follow local responses."""

import json

import pytest
from click.testing import CliRunner

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import QSFImportWarning, import_qsf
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


def broken_score(index=1):
    data, arm = experiment()
    fields = arm["Flow"][index + 1]["Flow"][0]["EmbeddedData"]
    fields[0]["Value"] = "$e{ 2 * e://Field/previous - 1) }"
    return data, arm


@pytest.mark.parametrize("index", [1, 2])
def test_repair_only_the_confirmed_arm_formula(tmp_path, index):
    from copy import deepcopy
    from tests.test_cli_qsf import invoke

    data, _ = broken_score(index)
    untouched = deepcopy(data)
    path = tmp_path / "study.qsf"
    path.write_text(json.dumps(data))
    opts = ("--allocation-scope", "trial")
    _, draft = invoke(path, tmp_path / "draft.ep", *opts)
    fid = f"FL_score{index}"
    decisions = draft["data"]["arm_formula_repairs"]
    assert list(decisions) == [fid]
    assert decisions[fid]["field"] == "score"
    assert decisions[fid]["original"] == "$e{ 2 * e://Field/previous - 1) }"
    assert decisions[fid]["replacement"] is None
    assert draft["data"]["arm_calculation_reviews"][0]["flow_id"] == fid
    decisions[fid]["replacement"] = "$e{ 4 * e://Field/previous + 1 }"
    settings = tmp_path / "confirmed.json"
    settings.write_text(json.dumps(decisions))
    result, ready = invoke(path, tmp_path / "ready.ep", *opts, "--arm-formula-repairs", str(settings))
    assert result.exit_code == 0, result.output
    assert ready["data"]["arm_formula_repairs"] == decisions
    assert "arm_calculation_reviews" not in ready["data"]
    saved = json.loads((tmp_path / "ready.ep.qsf-report.json").read_text())
    assert saved["arm_formula_repairs"] == decisions
    with pytest.warns(QSFImportWarning, match="Validation"):
        survey = Survey.from_qsf(data, allocation_scope="trial", arm_formula_repairs=decisions)
    survey = Survey.from_dict(survey.to_dict())
    init, plan = ready["data"]["arm_calculations"]
    for pos, choice in enumerate(["Buy", "Sell"], 1):
        ctx = {plan["decision"]["question"]: {"answer": choice}}
        previous = init["fields"]["previous"]
        ctx[previous] = survey[previous].answer_question_directly(ctx)
        actual = survey[plan["fields"]["score"]].answer_question_directly(ctx)["answer"]
        assert actual == (3 if pos == index else (0 if pos == 1 else -1))
    assert data == untouched
    assert import_qsf(data, allocation_scope="trial").arm_formula_repairs[fid]["replacement"] is None


@pytest.mark.parametrize("bad", ["scope", "mapping", "missing", "extra", "changed", "valid", "duplicate",
                                 "field", "original", "unsafe", "unknown", "unbounded", "downstream",
                                 "malformed", "empty", "self", "random", "unconfirmed", "shared"])
def test_repair_requires_a_broken_write_and_valid_whole_chain(bad):
    data, arm = broken_score()
    fid = "FL_score1"
    steps = arm["Flow"]
    if bad == "shared":
        for i in (2, 3):
            steps[i]["Flow"][0]["EmbeddedData"][0]["Value"] = "$e{ 1 }"
            steps[i]["Flow"][0]["EmbeddedData"][1]["Value"] = "$e{ 2) }"
        assert not import_qsf(data, allocation_scope="test").arm_formula_repairs
        return
    record = import_qsf(data, allocation_scope="test").arm_formula_repairs[fid]
    record["replacement"] = "$e{ 1 }"
    decisions = {fid: record}
    if bad == "mapping":
        decisions = [fid]
    elif bad == "missing":
        decisions = {}
    elif bad == "extra":
        decisions["FL_other"] = record
    elif bad == "changed":
        steps[1]["EmbeddedData"][0]["Value"] = "$e{ .25 }"
    elif bad == "valid":
        steps[2]["Flow"][0]["EmbeddedData"][0]["Value"] = "$e{ .5 }"
    elif bad == "duplicate":
        steps[1]["FlowID"] = fid
    elif bad in ("field", "original"):
        record[bad] = "other"
    elif bad != "scope":
        record["replacement"] = {
            "unsafe": "$e{ fn(1) }", "unknown": "$e{ e://Field/missing }",
            "unbounded": "$e{ 1 / (2 - 2) }", "downstream": "$e{ 101 }",
            "malformed": "$e{ 2 + }", "empty": "", "self": "$e{ e://Field/score }",
            "random": "${rand://int/1:2}", "unconfirmed": None,
        }[bad]
    with pytest.raises(ValueError, match="arm_formula_repairs"):
        import_qsf(data, allocation_scope=None if bad == "scope" else "test", arm_formula_repairs=decisions)
