"""An incoming condition skips allocation while retaining the supplied treatment fields."""

import pytest

from edsl import Agent, Model, Scenario, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer


def source(evenly):
    data = instrument([["intro"], ["control"], ["active"]])
    root = data["SurveyElements"][-1]["Payload"]
    intro, *blocks = root["Flow"]

    def branch(flow_id, operator, operand, child):
        test = dict(
            Type="Expression",
            LogicType="EmbeddedField",
            LeftOperand="cond",
            Operator=operator,
        )
        if operand is not None:
            test["RightOperand"] = operand
        return dict(
            Type="Branch",
            FlowID=flow_id,
            Flow=[child],
            BranchLogic={"Type": "BooleanExpression", "0": {"Type": "If", "0": test}},
        )

    rows = [
        dict(
            Type="EmbeddedData",
            FlowID="FL_row" + code,
            EmbeddedData=[
                dict(Type="Custom", Field="cond", Value=code),
                dict(Type="Custom", Field="label", Value=label),
            ],
        )
        for code, label in [("1", "Control"), ("2", "Active")]
    ]
    draw = randomizer(rows, "FL_draw", SubSet=1, EvenPresentation=evenly)
    root["Flow"] = [
        intro,
        branch("FL_missing", "Empty", None, draw),
        *(
            branch("FL_path" + str(i), "EqualTo", str(i), block)
            for i, block in enumerate(blocks, 1)
        ),
    ]
    return data


@pytest.mark.parametrize("evenly", [True, False])
def test_default_assignment_reopens_and_respects_the_incoming_scenario(
    evenly, tmp_path
):
    report = import_qsf(source(evenly), allocation_scope=str(tmp_path))
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    draw = next(a for a in report.assignments if a["flow_id"] == "FL_draw")
    draw_name = draw["question"] if evenly else draw["draw"]
    allocated = []
    for rid, fields in enumerate(
        [{"cond": "2", "label": "preassigned"}, {"cond": "other"}, {}, {"cond": ""}]
    ):
        results = (
            survey.by(Scenario(fields))
            .by(Agent(traits={"respondent_id": str(rid)}))
            .by(Model("test", canned_response="ok"))
            .run(
                cache=False,
                disable_remote_inference=True,
                disable_remote_cache=True,
                progress_bar=False,
                stop_on_exceptions=True,
            )
        )
        answer = results[0].answer
        code = answer[draw["fields"]["cond"]]
        label = answer[draw["fields"]["label"]]
        if fields.get("cond"):
            assert answer.get(draw_name) is None
            assert (code, label) == (fields["cond"], fields.get("label", ""))
            if evenly:
                assert not any(
                    e["kind"] == "write" and e["status"] == "applied"
                    for b in results.shared_state.get("bindings", [])
                    for e in b["events"]
                )
        else:
            assert answer[draw_name] is not None
            assert (code, label) in [("1", "Control"), ("2", "Active")]
            allocated.append(code)
        assert (answer.get("control") == "ok") == (code == "1")
        assert (answer.get("active") == "ok") == (code == "2")
    if evenly:
        assert sorted(allocated) == ["1", "2"]


def test_unknown_script_can_change_the_condition():
    data = source(True)
    data["SurveyElements"][0]["Payload"]["QuestionJS"] = "changeTheCondition();"
    report = import_qsf(data, allocation_scope="study")
    assert any(
        d.source_id == "FL_missing" and d.feature == "BranchLogic"
        for d in report.diagnostics
    )
