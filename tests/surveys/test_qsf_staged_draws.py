"""A later draw can fill or replace values assigned at an earlier step."""

from collections import Counter
from copy import deepcopy

import pytest

from edsl import Agent, Model, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_default_treatment import source
from tests.surveys.test_qsf_native_randomization import randomizer
from tests.surveys.test_qsf_piped_writes import write


def staged(even=True):
    data = source(even)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    gate = flow[1]["BranchLogic"]["0"]["0"]
    gate.update(LeftOperand="second", Operator="EqualTo", RightOperand="yes")
    flow.insert(
        0,
        randomizer(
            [write(0, cond="1", label="Fixed", second="no"), write(1, second="yes")],
            "FL_initial",
            SubSet=1,
            EvenPresentation=True,
        ),
    )
    data["SurveyElements"][0]["Payload"]["QuestionText"] = "Before ${e://Field/label}"
    data["SurveyElements"][1]["Payload"]["QuestionText"] = "After ${e://Field/label}"
    return data, flow


@pytest.mark.parametrize("even", [True, False])
def test_only_eligible_respondents_draw_and_later_pages_read_latest_value(
    even, tmp_path
):
    data, _ = staged(even)
    report = import_qsf(data, allocation_scope=str(tmp_path))
    assert not report.diagnostics
    assert report.scenario_list_method == "balanced"
    first, later = report.assignments
    assert first["fields"]["cond"] != later["fields"]["cond"]
    path = str(tmp_path / "staged.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    allocation = later["question"] if even else later["draw"]
    taken = Counter()
    for i in range(6):
        scenario = report.scenario_list[i % 2]
        (result,) = (
            survey.by(scenario)
            .by(Agent(traits={"respondent_id": f"respondent-{i}"}))
            .by(Model("test", canned_response="ok"))
            .run(
                cache=False,
                disable_remote_inference=True,
                disable_remote_cache=True,
                progress_bar=False,
                stop_on_exceptions=True,
            )
        )
        choice = result.answer.get(allocation)
        assert result.answer[first["fields"]["label"]] == scenario.get("label", "")
        if i % 2:
            assert choice is not None
            index = int(choice) if even else int(2 * choice)
            taken[index] += 1
            expected = [("1", "Control"), ("2", "Active")][index]
        else:
            assert choice is None
            expected = ("1", "Fixed")
        for key, value in zip(("cond", "label"), expected):
            assert result.answer[later["fields"][key]] == value
        assert bool(result.answer.get("control")) == (expected[0] == "1")
        assert bool(result.answer.get("active")) == (expected[0] == "2")
        if expected[0] == "1":
            assert (
                f"After {expected[1]}" in result["prompt"]["control_user_prompt"].text
            )
    if even:
        assert sorted(taken.values()) == [1, 2]


@pytest.mark.parametrize("even", [True, False])
def test_partial_overwrite_keeps_prior_answer_on_omitted_arm(even):
    data, flow = staged(even)
    followup = flow[2]["Flow"][0]
    flow[2:] = [followup]
    followup["Flow"][0] = write(2, label="Updated")
    report = import_qsf(data, allocation_scope="stage")
    assert not report.diagnostics
    first, later = report.assignments
    survey = Survey.from_dict(report.survey.to_dict())
    for row in report.scenario_list:
        context = {"scenario": row}
        old = first["fields"]["cond"]
        context[old] = survey[old].answer_question_directly(context)
        for index in (0, 1):
            context[later.get("question") or later["draw"]] = {
                "answer": str(index) if even else index * 0.5
            }
            output = survey[later["fields"]["cond"]].answer_question_directly(context)
            assert output["answer"] == ("2" if index else row.get("cond", ""))


@pytest.mark.parametrize("issue", ["unknown", "extra", "unresolved", "shuffle"])
def test_unsupported_writer_or_guard_cannot_leave_stale_routes(issue):
    data, flow = staged()
    if issue == "unknown":
        flow.insert(2, {"Type": "WebService", "FlowID": "FL_opaque"})
    elif issue == "extra":
        flow.append(write(3, cond="3"))
    elif issue == "unresolved":
        flow[2]["BranchLogic"]["0"]["0"]["LeftOperand"] = "missing"
        # A later declaration rules out a contact-list input at entry.
        flow.append(write("late", missing="yes"))
    else:
        flow[:3] = [randomizer(deepcopy(flow[:3]), "FL_shuffled")]
    report = import_qsf(data, allocation_scope="stage")
    assert any(
        d.feature == "BranchLogic" and d.source_id == "FL_path1"
        for d in report.diagnostics
    )


@pytest.mark.parametrize("case", ["later_default", "unknown_writer", "hidden_default"])
def test_pick_one_cannot_assume_a_default_with_unresolved_writers(case):
    data, flow = staged()
    default = write("base", label="Fixed", cond="0")
    flow[0] = default
    draw = flow[2]["Flow"][0]
    flow[2] = draw
    if case == "later_default":
        flow.append(flow.pop(0))
    elif case == "unknown_writer":
        flow.append(write("later", label="${e://Field/missing}"))
    else:
        default["EmbeddedData"][0]["DataVisibility"] = ["Private"]
    result = import_qsf(data, allocation_scope="test")
    assert any(d.feature == "Randomizer" for d in result.diagnostics)
