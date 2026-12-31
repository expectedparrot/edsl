"""Conditional fields under a randomizer that selects its only alternative."""

from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import randomizer
from tests.surveys.test_qsf_piped_writes import write
from tests.surveys.test_qsf_stratified_allocation import branch, run, source


def single_write(even):
    doc = source()
    elements = doc["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    intro, last = flow[0], flow[-1]
    target = flow[1]["Flow"][0]["Flow"][0]
    draw = randomizer([write(1, arm="40")], "FL_draw", SubSet="1", EvenPresentation=even)
    flow[:] = [intro, branch("QIDgender", 1, [draw, target], "FL_gate"), last]
    elements[1]["Payload"]["DisplayLogic"] = {
        "Type": "BooleanExpression",
        "0": {"Type": "If", "0": dict(Type="Expression", LogicType="EmbeddedField",
                                         LeftOperand="arm", Operator="EqualTo", RightOperand="40")},
    }
    elements[3]["Payload"]["QuestionText"] = "Last [${e://Field/arm}]"
    return doc, draw


@pytest.mark.parametrize("even", [True, False])
def test_single_write_keeps_the_gate_and_the_field_identity(even):
    doc, _ = single_write(even)
    original = deepcopy(doc)
    report = import_qsf(doc)
    assert doc == original and not report.diagnostics
    plan, = report.assignments
    assert plan["kind"] == "conditional_literal_write"
    assert (plan["branch_flow_id"], plan["flow_id"]) == ("FL_gate", "FL_write_1")
    survey = Survey.from_dict(report.survey.to_dict())
    assert all(q.question_type != "random" for q in survey.questions)
    for result in run(survey, [("inside", "Woman", "Older"), ("outside", "Man", "Older")]):
        inside = result.agent.traits["respondent_id"] == "inside"
        assert bool(result.answer.get("control")) == inside
        assert result.answer[plan["fields"]["arm"]] == ("40" if inside else "")


@pytest.mark.parametrize("extra", [dict(Count=2), dict(SubSet=0), dict(UnknownOption=True)])
def test_ambiguous_draw_is_never_a_mandatory_write(extra):
    doc, draw = single_write(True)
    draw.update(extra)
    report = import_qsf(doc)
    assert not any(p.get("kind") == "conditional_literal_write" for p in report.assignments)
    assert any(d.feature in ("Randomizer", "DisplayLogic") for d in report.diagnostics)
