"""A decision made inside a selected group cannot affect the allocation."""

from collections import Counter

import pytest

from edsl import Agent, AgentList, Model, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_stratified_allocation import branch


def design(*, balanced=True, negative=False, stop=False):
    data = instrument([["choice"], ["left"], ["right"], ["finish"]])
    elements = data["SurveyElements"]
    elements[0]["Payload"].update(
        QuestionType="MC", Selector="SAVR", ChoiceOrder=["1", "2"],
        Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}},
    )
    flow = elements[-1]["Payload"]["Flow"]
    choice, left, right, finish = flow
    arms = []
    for index, block in enumerate([left, right]):
        follow = branch("QIDchoice", 1, [block], f"FL_follow{index}")
        if negative:
            follow["BranchLogic"]["0"]["0"]["Operator"] = "NotSelected"
        if stop:
            follow["Flow"].append({"Type": "EndSurvey", "FlowID": f"FL_stop{index}"})
        arms.append({
            "Type": "Group", "FlowID": f"FL_arm{index}",
            "Flow": [dict(choice, FlowID=f"FL_choice{index}"), follow],
        })
    flow[:] = [randomizer(arms, SubSet=1, EvenPresentation=balanced), finish]
    return data


def respond(self, question, scenario):
    if question.question_type == "multiple_choice":
        return self.traits["pick"]
    return "ok"


@pytest.mark.parametrize("balanced", [True, False])
@pytest.mark.parametrize("negative", [True, False])
def test_only_the_selected_visit_can_activate_a_followup(balanced, negative):
    report = import_qsf(design(balanced=balanced, negative=negative), allocation_scope="inside")
    assert not any(d.feature in {"Randomizer", "BranchLogic"} for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    audit, = report.assignments
    assert audit.get("eligibility") is None
    people = AgentList()
    for i in range(8):
        person = Agent(traits={"respondent_id": str(i), "pick": "Yes" if i < 4 else "No"})
        person.add_direct_question_answering_method(respond)
        people.append(person)
    results = survey.by(people).by(Model("test")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )
    observed = Counter()
    for result in results:
        answers = result.answer
        index = int(answers[audit["question"]]) if balanced else int(answers[audit["draw"]] >= 0.5)
        observed[index] += 1
        for i, name in enumerate(("left", "right")):
            expected = i == index and (result.agent.traits["pick"] == "Yes") != negative
            assert (answers.get(name) == "ok") == expected
        assert answers["finish"] == "ok"
    if balanced:
        assert observed == {0: 4, 1: 4}


def test_internal_exit_keeps_both_guards():
    report = import_qsf(design(stop=True), allocation_scope="inside")
    assert not any(d.feature in {"Randomizer", "BranchLogic", "EndSurvey"} for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    audit, = report.assignments
    assert len(report.flow_endings) == 2
    for i, end in enumerate(report.flow_endings):
        source = audit["alternatives"][i]["questions"][0]
        pos = survey.question_name_to_index[end["question"]]
        rule, = survey.rule_collection.applicable_rules(pos, before_rule=True)
        for arm, answer in [(i, "Yes"), (i, "No"), (1-i, "Yes")]:
            assert rule.evaluate({audit["question"]: str(arm), source: answer}) == (
                arm != i or answer != "Yes"
            )


def test_invalid_inner_action_keeps_draw_unresolved():
    data = design()
    arm = data["SurveyElements"][-1]["Payload"]["Flow"][0]["Flow"][0]
    arm["Flow"][1]["Flow"].append({"Type": "WebService", "FlowID": "FL_external"})
    report = import_qsf(data, allocation_scope="inside")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not report.assignments
