"""Test shuffled groups that have further routing or allocation inside them."""

import pytest
from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_stratified_allocation import branch
from tests.surveys.test_qsf_text_piping import source, PIPE


def path(survey, seed, answers):
    plan = survey.draw_question_plan(order_seed=seed)
    assert plan == survey.draw_question_plan(order_seed=seed)
    order = plan["order"]
    page = survey.next_group(order=order)
    visited = []
    while not page["is_end"]:
        visited.extend(page["question_names"])
        page = survey.next_group(page["group_name"], answers, order=order)
    return tuple(visited)


def nested():
    data = instrument([["entry"], ["left"], ["right"], ["fixed"], ["end"]])
    question = data["SurveyElements"][0]["Payload"]
    question.update(
        QuestionType="MC",
        Selector="SAVR",
        Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}},
        ChoiceOrder=[1, 2],
    )
    root = data["SurveyElements"][-1]["Payload"]
    entry, left, right, fixed, end = root["Flow"]
    body = [
        branch("QIDentry", 1, [left], "FL_yes"),
        branch("QIDentry", 2, [right], "FL_no"),
    ]
    arm = branch("QIDentry", 1, body, "FL_arm")
    draw = randomizer([arm, fixed])
    root["Flow"] = [entry, branch("QIDentry", 1, [draw], "FL_outer"), end]
    return data, arm


def test_guarded_permutation_filters_nested_branches_before_serving():
    data, _ = nested()
    report = import_qsf(data)
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    seen = set()
    for seed in range(12):
        assert path(survey, seed, {"entry": "No"}) == ("entry", "end")
        seen.add(path(survey, seed, {"entry": "Yes"}))
    assert seen == {
        ("entry", "left", "fixed", "end"),
        ("entry", "fixed", "left", "end"),
    }


@pytest.mark.parametrize("case", ["sibling", "unknown", "action", "custom"])
def test_unresolved_nested_arms_stay_under_review(case):
    data, arm = nested()
    child = arm["Flow"][0]
    if case == "action":
        child["Flow"].append({"Type": "WebService", "FlowID": "FL_side"})
    elif case == "custom":
        child["CustomAction"] = True
    else:
        target = "QIDfixed" if case == "sibling" else "QIDmissing"
        if case == "sibling":
            data["SurveyElements"][3]["Payload"].update(
                QuestionType="MC",
                Selector="SAVR",
                Choices={"1": {"Display": "One"}, "2": {"Display": "Two"}},
                ChoiceOrder=[1, 2],
            )
        arm["Flow"][0] = branch(target, 1, child["Flow"], "FL_yes")
    report = import_qsf(data)
    assert any(
        d.source_id == "FL_order" and d.feature == "Randomizer"
        for d in report.diagnostics
    )
    assert all(p.get("flow_id") != "FL_order" for p in report.assignments)


@pytest.mark.parametrize("balanced", [False, True])
def test_deep_permutation_keeps_inner_draw_nested(balanced):
    data = instrument([["a"], ["b"], ["left"], ["right"], ["end"]])
    root = data["SurveyElements"][-1]["Payload"]
    a, b, left, right, end = root["Flow"]
    inner = randomizer([left, right], "FL_draw", SubSet=1, EvenPresentation=balanced)
    root["Flow"] = [randomizer([a, randomizer([b, inner], "FL_nested")]), end]
    report = import_qsf(data, allocation_scope="deep")
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    (draw,) = [p for p in report.assignments if p["flow_id"] == "FL_draw"]
    name = draw["question" if balanced else "draw"]
    assert len(survey.question_order["block_order"]) == 2
    if balanced:
        assert name in survey._state_before_writes
    for index, selected in enumerate(("left", "right")):
        answers = {name: str(index) if balanced else index / 2 + 0.25}
        seen = set()
        for seed in range(24):
            sequence = path(survey, seed, answers)
            assert sequence.index(name) < sequence.index(selected)
            seen.add(tuple(q for q in sequence if q != name))
        assert seen == {
            ("a", "b", selected, "end"),
            ("a", selected, "b", "end"),
            ("b", selected, "a", "end"),
            (selected, "b", "a", "end"),
        }


def test_dollar_before_a_price_keeps_the_amount_and_real_unresolved_pipes():
    data, _, follow = source()
    follow["QuestionText"] = "Cost: $" + PIPE
    report = import_qsf(data)
    assert not report.diagnostics
    name, target = report.survey.question_names
    assert (
        report.survey[target].render({name: {"answer": "12.50"}}).question_text
        == "Cost: $12.50"
    )
    follow["QuestionText"] += " or $${e://Field/unknown}"
    assert any(d.feature == "PipedText" for d in import_qsf(data).diagnostics)


@pytest.mark.parametrize("balanced", [False, True])
def test_pick_one_keeps_a_gated_inner_shuffle_as_one_arm(balanced):
    data, _ = nested()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    draw = flow[1]["Flow"][0]
    other = dict(flow[2], FlowID="FL_control")
    flow[1] = randomizer([draw, other], "FL_sample", SubSet=1, EvenPresentation=balanced)
    flow.pop()
    result = import_qsf(data, allocation_scope="picked_pages")
    assert not result.diagnostics
    saved = Survey.from_dict(result.survey.to_dict())
    parent, = [a for a in result.assignments if a["flow_id"] == "FL_sample"]
    key = parent["question" if balanced else "draw"]
    paths = set()
    for seed in range(24):
        for answer in ("No", "Yes"):
            control = {key: "1" if balanced else 0.8, "entry": answer}
            assert path(saved, seed, control) == ("entry", key, "end")
            chosen = {key: "0" if balanced else 0.2, "entry": answer}
            paths.add(path(saved, seed, chosen))
    assert paths == {
        ("entry", key, "fixed"),
        ("entry", key, "left", "fixed"),
        ("entry", key, "fixed", "left"),
    }


def screened_draw():
    data, _ = nested()
    root = data["SurveyElements"][-1]["Payload"]
    entry, _, end = root["Flow"]
    def gate(i, target):
        return branch("QIDentry", 1, [target], f"FL_gate_{i}")
    left, right, fixed = [
        dict(Type="Block", ID=f"BL_{i}", FlowID=f"FL_{i}") for i in (1, 2, 3)
    ]
    lottery = randomizer([gate(1, left), gate(2, right)], "FL_pick", SubSet=1)
    root["Flow"] = [entry, randomizer([lottery, fixed]), end]
    return data, lottery


def test_uniform_draw_with_shared_screen_moves_as_one_block(tmp_path):
    data, _ = screened_draw()
    report = import_qsf(data)
    assert not report.diagnostics
    assignment, = [a for a in report.assignments if a.get("flow_id") == "FL_pick"]
    draw = assignment["draw"]
    assert assignment["alternatives"] == ["FL_gate_1", "FL_gate_2"]
    file = str(tmp_path / "screen.ep")
    report.survey.save(file, sync_coop=False)
    survey = Survey.git.load(file, sync_coop=False)
    for value, chosen in [(0, "left"), (0.499, "left"), (0.5, "right"), (0.999, "right")]:
        seen = set()
        for seed in range(12):
            assert path(survey, seed, {"entry": "No"}) == ("entry", "fixed", "end")
            seen.add(path(survey, seed, {"entry": "Yes", draw: value}))
        assert seen == {
            ("entry", draw, chosen, "fixed", "end"),
            ("entry", "fixed", draw, chosen, "end"),
        }


@pytest.mark.parametrize("change", ["distinct", "unknown", "later", "metadata"])
def test_uniform_draw_cannot_assume_shared_eligibility(change):
    data, lottery = screened_draw()
    last = lottery["Flow"][-1]
    test = last["BranchLogic"]["0"]["0"]
    if change == "distinct":
        test["ChoiceLocator"] = "q://QIDentry/SelectableChoice/2"
    elif change == "unknown":
        test["Operator"] = "Unknown"
    elif change == "later":
        for arm in lottery["Flow"]:
            arm["BranchLogic"]["0"]["0"].update(
                QuestionID="QIDfixed", ChoiceLocator="q://QIDfixed/SelectableChoice/1"
            )
    else:
        last["Settings"] = {"unsupported": True}
    result = import_qsf(data)
    assert any(d.feature == "Randomizer" for d in result.diagnostics)
    assert not any(a.get("flow_id") == "FL_pick" for a in result.assignments)
