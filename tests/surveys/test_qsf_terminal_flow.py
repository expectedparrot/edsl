"""A top-level end is a boundary for execution, including field analysis."""

from copy import deepcopy
import pytest

from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_completion_redirects import redirect_survey
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_piped_writes import write


def stopped():
    data = instrument([["start"], ["later"]])
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.insert(1, {"Type": "EndSurvey", "FlowID": "FL_end"})
    return data


def test_unreachable_writes_do_not_compete_with_balanced_assignment():
    data = stopped()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.insert(1, randomizer([write(0, arm="A"), write(1, arm="B")],
                              SubSet=1, EvenPresentation=True))
    flow.append(write(2, arm="C"))
    before = deepcopy(data)
    report = import_qsf(data, allocation_scope="study", include_archived_questions=True)
    assert data == before and report.source.flow.raw["Flow"] == flow
    assert not report.diagnostics
    assert report.after_end_flow_ids == ["FL_1", "FL_write_2"]
    assert [item["flow_id"] for item in report.assignments if "state_id" in item] == ["FL_order"]
    marker, = report.flow_endings
    assert marker["flow_id"] == "FL_end" and not marker["skip_if"]
    assert report.survey.question_names[0] == "start"
    assert report.survey.question_names[-1] == marker["question"]
    assert "later" not in report.survey.question_names
    assert report.archived_questions.survey.question_names == ["later"]


@pytest.mark.parametrize("setting", [
    {"BranchLogic": {"Type": "BooleanExpression"}},
    {"Options": {"unknown": True}},
    {"FlowID": "FL_0"},
])
def test_ambiguous_stop_does_not_hide_later_questions(setting):
    data = stopped()
    data["SurveyElements"][-1]["Payload"]["Flow"][1].update(setting)
    report = import_qsf(data)
    assert not report.after_end_flow_ids
    assert "later" in report.survey.question_names


def test_conditional_exit_does_not_cut_off_later_allocations():
    report = import_qsf(redirect_survey(), allocation_scope="study")
    assert not report.after_end_flow_ids
    assert report.flow_endings[0]["skip_if"]
    assert any("state_id" in item for item in report.assignments) and "end" in report.survey.question_names
