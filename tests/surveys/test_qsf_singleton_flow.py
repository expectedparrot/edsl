from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import randomizer
from tests.surveys.test_qsf_page_timers import source
from tests.surveys.test_qsf_stratified_allocation import field_and_block_source


def wrap(node, **settings):
    return randomizer([node], "FL_only", **{"SubSet": 1, **settings})


@pytest.mark.parametrize("even", [True, False])
def test_singleton_preserves_timed_page_without_a_draw(even):
    data, _, _ = source()
    baseline = import_qsf(data)
    flow = next(
        e["Payload"]["Flow"] for e in data["SurveyElements"] if e["Element"] == "FL"
    )
    flow[0] = wrap(flow[0], EvenPresentation=even)
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original and report.source.flow.children[0].id == "FL_only"
    assert report.survey.to_dict() == baseline.survey.to_dict()
    assert report.page_timers == baseline.page_timers
    assert report.humanize_schema == baseline.humanize_schema
    assert report.assignments == baseline.assignments == []
    assert report.diagnostics == baseline.diagnostics


@pytest.mark.parametrize(
    "settings",
    [
        {"SubSet": 0},
        {"Count": 2},
        {"OtherAction": True},
        {"EvenPresentation": "unknown"},
    ],
)
def test_inconsistent_singleton_stays_under_review(settings):
    data, _, _ = source()
    flow = next(
        e["Payload"]["Flow"] for e in data["SurveyElements"] if e["Element"] == "FL"
    )
    flow[0] = wrap(flow[0], **settings)
    report = import_qsf(data)
    assert any(
        d.feature == "Randomizer" and d.source_id == "FL_only"
        for d in report.diagnostics
    )
    assert all("reason" in t for t in report.page_timers)


def test_only_child_can_be_a_real_treatment_draw(tmp_path):
    data, _ = field_and_block_source(True)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[0] = wrap(flow[0], EvenPresentation=True)
    report = import_qsf(data, allocation_scope="test")
    assert report.scenario_list_method == "balanced"
    (plan,) = report.assignments
    assert plan["flow_id"] == "FL_draw"
    assert [r[plan["arm_index_field"]] for r in report.scenario_list] == ["0", "1"]
    path = str(tmp_path / "wrapped.ep")
    report.survey.save(path, sync_coop=False)
    assert Survey.git.load(path, sync_coop=False).to_dict() == report.survey.to_dict()
