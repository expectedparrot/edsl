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


@pytest.mark.parametrize(
    "settings",
    [
        {"Flow": [], "EvenPresentation": True},
        {"EvenPresentation": False},
        {"Flow": [], "Count": "0"},
    ],
)
def test_empty_draw_preserves_real_entry_allocation_and_page_order(settings):
    data, _ = field_and_block_source(True)
    baseline = import_qsf(data, allocation_scope="test")
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    empty = {"Type": "BlockRandomizer", "SubSet": 0, "FlowID": "FL_empty", **settings}
    flow.insert(0, empty)
    report = import_qsf(data, allocation_scope="test")
    assert report.source.flow.children[0].id == "FL_empty"
    assert report.diagnostics == baseline.diagnostics
    assert report.scenario_list_method == baseline.scenario_list_method == "balanced"
    assert report.scenario_list == baseline.scenario_list
    assert report.assignments == baseline.assignments
    assert Survey.from_dict(report.survey.to_dict()) == baseline.survey


@pytest.mark.parametrize(
    "settings",
    [
        {"SubSet": 1},
        {"Count": 1},
        {"OtherAction": True},
        {"Flow": {}},
        {"EvenPresentation": "unknown"},
    ],
)
def test_empty_draw_with_inconsistent_or_unknown_settings_keeps_finding(settings):
    data, _, _ = source()
    flow = next(
        e["Payload"]["Flow"] for e in data["SurveyElements"] if e["Element"] == "FL"
    )
    flow.insert(
        0, {"Type": "BlockRandomizer", "FlowID": "FL_empty", "SubSet": 0, **settings}
    )
    report = import_qsf(data)
    assert any(
        d.source_id == "FL_empty" and d.feature == "Randomizer"
        for d in report.diagnostics
    )


@pytest.mark.parametrize("even", [False, True])
def test_empty_alternative_keeps_its_slot_in_a_real_draw(even):
    data, _, _ = source()
    flow = next(
        e["Payload"]["Flow"] for e in data["SurveyElements"] if e["Element"] == "FL"
    )
    empty = randomizer([], "FL_empty", SubSet=0)
    flow[0] = randomizer([empty, flow[0]], "FL_parent", SubSet=1, EvenPresentation=even)
    report = import_qsf(data, allocation_scope="test")
    assert not any(d.feature == "Randomizer" for d in report.diagnostics)
    assert "timer" in report.page_timers[0]
    plan, = report.assignments
    survey = Survey.from_dict(report.survey.to_dict())
    first = survey.next_group()
    name, = first["question_names"]
    if even:
        assert plan["question"] == name
        assert plan["alternatives"][0]["questions"] == []
        assert plan["alternatives"][1]["questions"] == ["consent", "feedback"]
        assert len(survey._state_before_writes[name]) == 1
    else:
        assert plan["draw"] == name
        assert plan["alternatives"][0] == "FL_empty"
    blank, real = ("0", "1") if even else (0.25, 0.75)
    assert survey.next_group(first["group_name"], {name: blank})["is_end"]
    assert survey.next_group(first["group_name"], {name: real})["question_names"] == ["consent"]


@pytest.mark.parametrize("even", [False, True])
def test_empty_steps_in_a_full_shuffle_preserve_all_live_permutations(even):
    from itertools import permutations
    from tests.surveys.test_qsf_native_randomization import instrument

    data = instrument([["a"], ["b"], ["c"], ["end"]])
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    empty = randomizer([], "FL_empty", SubSet=0)
    flow[:3] = [randomizer([*flow[:2], wrap(empty), flow[2]], Count="4", EvenPresentation=even)]
    original = deepcopy(data)
    report = import_qsf(data)
    assert report.diagnostics == []
    assert data == original
    assert report.source.flow.children[0].randomizer.present == 4
    survey = Survey.from_dict(report.survey.to_dict())
    assert {
        tuple(survey.draw_question_plan(order_seed=i)["order"]) for i in range(80)
    } == {(*p, "end") for p in permutations(["a", "b", "c"])}


@pytest.mark.parametrize("even", [False, True])
def test_malformed_empty_arm_keeps_parent_under_review(even):
    data, _, _ = source()
    flow = next(e["Payload"]["Flow"] for e in data["SurveyElements"] if e["Element"] == "FL")
    empty = randomizer([], "FL_empty", SubSet=0, OtherAction=True)
    flow[0] = randomizer([empty, flow[0]], "FL_parent", SubSet=1, EvenPresentation=even)
    report = import_qsf(data, allocation_scope="test")
    assert any(d.source_id == "FL_parent" and d.feature == "Randomizer" for d in report.diagnostics)
    assert any("unresolved" in t["reason"].lower() for t in report.page_timers)


def zero_draw_source():
    from tests.surveys.test_qsf_native_randomization import instrument

    data = instrument([["start"], ["finish"]])
    draw = randomizer([
        dict(Type="EmbeddedData", FlowID="FL_" + value,
             EmbeddedData=[dict(Type="Custom", Field="treatment", Value=value)])
        for value in ("one", "two")
    ], SubSet=0, EvenPresentation=True)
    data["SurveyElements"][-1]["Payload"]["Flow"].insert(1, draw)
    return data, draw


def test_zero_draw_keeps_source_without_creating_unused_assignments():
    data, draw = zero_draw_source()
    original = deepcopy(data)
    report = import_qsf(data)
    assert report.inactive_field_draws == [{"flow_id": "FL_order", "fields": ["treatment"]}]
    assert data == original and report.source.flow.children[1].raw == draw
    assert not report.assignments and not report.diagnostics
    data["SurveyElements"][-1]["Payload"]["Flow"].pop(1)
    assert report.survey.to_dict() == import_qsf(data).survey.to_dict()


@pytest.mark.parametrize("case", ["pipe", "url", "live", "action", "count", "extra", "dynamic", "flag"])
def test_ambiguous_zero_draw_stays_under_review(case):
    data, draw = zero_draw_source()
    if case == "pipe":
        data["SurveyElements"][1]["Payload"]["QuestionText"] = "${e://Field/treatment}"
    elif case == "url":
        data["SurveyEntry"]["URL"] = "https://example.org/%74reatMENT"
    elif case == "live":
        data["SurveyElements"][1]["Payload"]["DisplayLogic"] = {
            "0": {"0": dict(LogicType="EmbeddedField", LeftOperand="treatment", Operator="NotEmpty")}
        }
    elif case == "action":
        draw["Flow"][0] = dict(Type="EndSurvey", FlowID="FL_end")
    elif case == "count":
        draw["Count"] = 1
    elif case == "extra":
        draw["Flow"][1]["ExtraAction"] = True
    elif case == "dynamic":
        draw["Flow"][1]["EmbeddedData"][0]["Value"] = "${e://Field/incoming}"
    else:
        draw["EvenPresentation"] = "unknown"
    report = import_qsf(data)
    assert not report.inactive_field_draws
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
