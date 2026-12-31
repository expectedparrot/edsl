"""Exit selection and exit position survive a QSF round trip."""

from collections import Counter
from copy import deepcopy

import pytest

from edsl import Model, Survey
from edsl.interop.qsf import import_qsf
from edsl.interop.qsf.logic import contradictory_selection
from tests.surveys.test_qsf_completion_redirects import ending
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_stratified_allocation import branch, run


def exits(label, count=2):
    return [ending(f"FL_{label}_{i}", f"https://example.org/{label}/{i}") for i in range(count)]


def with_draw(draw):
    data = instrument([["start"], ["later"]])
    data["SurveyElements"][-1]["Payload"]["Flow"].insert(1, draw)
    return data


@pytest.mark.parametrize("balanced", [True, False])
def test_pick_one_exit_runs_exactly_one_marker(balanced):
    arms = exits("reward")
    data = with_draw(randomizer(arms, SubSet=1, EvenPresentation=balanced))
    report = import_qsf(data, allocation_scope="experiment")
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    urls = report.humanize_schema["survey"]["completion_redirects"]["by_question"]
    assert {urls[s["question"]] for s in report.flow_endings} == {
        a["Options"]["EOSRedirectURL"] for a in arms
    }
    counts = Counter()
    for row in run(survey, [(str(i), "", "") for i in range(8)]):
        selected, = [name for name in urls if row.answer.get(name) == "end"]
        counts[selected] += 1
        assert row.answer["start"] == "ok" and row.answer.get("later") is None
    if balanced:
        assert counts == Counter({name: 4 for name in urls})


def test_nested_endings_reserve_only_the_reached_draw():
    arms = [randomizer(exits(name, count), f"FL_{name}", SubSet=1, EvenPresentation=True)
            for name, count in [("left", 2), ("right", 3)]]
    data = with_draw(randomizer(arms, SubSet=1, EvenPresentation=True))
    report = import_qsf(data, allocation_scope="study")
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    gates = {a["flow_id"]: a["question"] for a in report.assignments if "state_id" in a}
    counts = Counter()
    results = run(survey, [(str(i), "", "") for i in range(12)])
    for row in results:
        key, = [e["flow_id"] for e in report.flow_endings if row.answer.get(e["question"]) == "end"]
        counts[key] += 1
        side = ["left", "right"][int(row.answer[gates["FL_order"]])]
        assert key.startswith(f"FL_{side}_")
        assert sum(row.answer.get(gates[k]) is not None for k in ("FL_left", "FL_right")) == 1
        assert row.answer.get("later") is None
    assert sorted(counts.values()) == [2, 2, 2, 3, 3]
    assert sum(e["kind"] == "write" for b in results.shared_state["bindings"]
               for e in b["events"]) == 24


def test_shuffled_exit_stops_at_its_drawn_position():
    data = instrument([["start"], ["left"], ["right"], ["later"]])
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[1:3] = [randomizer([*flow[1:3], {"Type": "EndSurvey", "FlowID": "FL_stop"}],
                            EvenPresentation=True)]
    report = import_qsf(data)
    assert not report.diagnostics
    marker = report.flow_endings[0]["question"]
    survey = Survey.from_dict(report.survey.to_dict())
    seen = set()
    for seed in range(32):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        seen.add(order.index(marker))
        answers = {marker + ".answer": "end"}
        page = survey.next_group(answers=answers, order=order)
        served = []
        while not page["is_end"]:
            served.extend(page["question_names"])
            page = survey.next_group(page["group_name"], answers, order=order)
        assert served == order[:order.index(marker) + 1]
    assert seen == {1, 2, 3}
    results = survey.by(Model("test", canned_response="ok")).run(
        n=8, cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )
    for row in results:
        order = row["randomization"]["planned_question_order"]
        assert row["randomization"]["exposure_order"] == order[:order.index(marker) + 1]


@pytest.mark.parametrize("count", [1, 2])
def test_unrecognized_exit_does_not_approve_a_draw(count):
    arms = exits("pay")
    arms[0]["Options"]["unknown"] = "active"
    report = import_qsf(with_draw(randomizer(arms, SubSet=count, EvenPresentation=True)),
                        allocation_scope="study")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)


def test_single_answer_contradiction_does_not_require_an_earlier_visit():
    data = instrument([["1"], ["hidden"], ["later"]])
    elements = data["SurveyElements"]
    question = elements[0]["Payload"]
    question.update(QuestionType="MC", Selector="SAVR", ChoiceOrder=["1", "2"],
                    Choices={"1": {"Display": "A"}, "2": {"Display": "B"}})
    flow = elements[-1]["Payload"]["Flow"]
    arm = branch("QID1", 1, [flow[1]], "FL_if")
    logic = arm["BranchLogic"]
    for index in range(2):
        test = deepcopy(logic["0"]["0"])
        locator = f"q://QID1/SelectableChoice/{index + 1}"
        test.update(QuestionIDFromLocator="QID1", LeftOperand=locator, ChoiceLocator=locator)
        if index:
            test["Conjuction"] = "And"
        logic["0"][str(index)] = test
    flow[:2] = [randomizer([flow[0], arm])]
    report = import_qsf(data)
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    for seed in range(10):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        page = survey.next_group(answers={}, order=order)
        assert page["question_names"] == ["qid1"]
        for choice in ("A", "B"):
            after = survey.next_group(page["group_name"], {"qid1": choice}, order=order)
            assert after["question_names"] == ["later"]

    def impossible():
        return contradictory_selection(logic, {"QID1": question}, {"QID1": 1})

    assert impossible()
    assert not contradictory_selection(logic, {"QID1": question}, {"QID1": 2})
    question["Selector"] = "MAVR"
    assert not impossible()
    question["Selector"] = "SAVR"
    logic["0"]["1"]["Conjuction"] = "Or"
    assert not impossible()
    logic["0"]["1"].update(Conjuction="And", QuestionIDFromLocator="QID2")
    assert not impossible()


def test_exit_draw_with_repeated_ids_is_not_a_verified_assignment():
    arms = exits("pay")
    arms[1]["FlowID"] = arms[0]["FlowID"]
    data = with_draw(randomizer(arms, SubSet=1, EvenPresentation=True))
    report = import_qsf(data, allocation_scope="study")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
