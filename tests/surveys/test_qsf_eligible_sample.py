"""Choose up to K eligible branches without replacement."""

from itertools import permutations, product

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_stratified_allocation import branch, run


def design():
    data = instrument([["gender"], ["a"], ["b"], ["c"], ["d"], ["end"]])
    elements = data["SurveyElements"]
    elements[0]["Payload"].update(
        QuestionType="MC", Selector="SAVR", ChoiceOrder=["1", "2", "3"],
        Choices={"1": {"Display": "Many"}, "2": {"Display": "One"}, "3": {"Display": "None eligible"}},
    )
    flow = elements[-1]["Payload"]["Flow"]
    gates = [
        branch("QIDgender", choice, [block], f"FL_gate_{i}")
        for i, (block, choice) in enumerate(zip(flow[1:-1], [1, 1, 1, 2]))
    ]
    flow[:] = [flow[0], randomizer(gates, SubSet=2), flow[-1]]
    return data


def test_persisted_numbers_uniformly_cover_ordered_pairs():
    report = import_qsf(design())
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    plan, = [a for a in report.assignments if a.get("kind") == "uniform_eligible_subset"]
    observed = []
    for a, b in product(range(3), range(2)):
        answers = {plan["pool"]: {"answer": ["0", "1", "2"]}}
        for name, index, size in zip(plan["draws"], (a, b), (3, 2)):
            answers[name] = {"answer": (index + 0.5) / size}
        value = survey[plan["question"]].answer_question_directly(answers)["answer"]
        observed.append(tuple(value.strip("|").split("|")))
    assert sorted(observed) == list(permutations("012", 2))


def test_sampling_is_limited_by_the_submitted_eligibility_pool():
    report = import_qsf(design())
    survey = Survey.from_dict(report.survey.to_dict())
    plan, = [a for a in report.assignments if a.get("kind") == "uniform_eligible_subset"]
    expected = {"Many": ["0", "1", "2"], "One": ["3"], "None eligible": []}
    results = run(survey, [(str(i), label, "") for i, label in enumerate(expected)])
    for row in results:
        pool = expected[row.answer["gender"]]
        assert row.answer[plan["pool"]] == pool
        sample = row.answer.get(plan["question"])
        selected = sample.strip("|").split("|") if sample else []
        assert len(set(selected)) == len(selected) == min(len(pool), 2)
        assert set(selected) <= set(pool)
        for i, name in enumerate("abcd"):
            assert (row.answer.get(name) == "ok") == (str(i) in selected)
        assert row.answer["end"] == "ok"


@pytest.mark.parametrize("change", ["unknown", "no_scope", "write", "settings", "balanced_settings"])
def test_ineligible_designs_never_fall_back_to_an_unconditional_sample(change):
    data = design()
    draw = data["SurveyElements"][-1]["Payload"]["Flow"][1]
    arm = draw["Flow"][0]
    if change == "unknown":
        arm["BranchLogic"]["0"]["0"]["Operator"] = "Unknown"
    elif change == "no_scope":
        draw["EvenPresentation"] = True
    elif change == "write":
        arm["Flow"].append({"Type": "EmbeddedData", "FlowID": "FL_extra"})
    else:
        draw["EvenPresentation"] = change == "balanced_settings"
        arm["Flow"][0]["Autofill"] = ["something"]
    report = import_qsf(data, allocation_scope=None if change == "no_scope" else "test")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not any(a.get("kind") == "uniform_eligible_subset" for a in report.assignments)
    assert not any(a.get("kind") == "balanced_block_subset" for a in report.assignments)


def test_skipped_enclosing_branch_never_samples_an_absent_pool():
    data = design()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[1] = branch("QIDgender", 1, [flow[1]], "FL_outer")
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    plan, = [a for a in report.assignments if a.get("kind") == "uniform_eligible_subset"]
    row, = run(survey, [("skipped", "One", "")])
    for name in [*plan["draws"], plan["pool"], plan["question"], *"abcd"]:
        assert row.answer.get(name) is None
    assert row.answer["end"] == "ok"


def test_balanced_sample_cannot_prove_exposure_in_an_unordered_sibling():
    data = design()
    elements = data["SurveyElements"]
    elements[-1]["Payload"]["Flow"][1]["EvenPresentation"] = True
    elements[1]["Payload"].update(QuestionType="DB", Selector="TB")
    elements[2]["Payload"]["DisplayLogic"] = {
        "Type": "BooleanExpression", "0": {"Type": "If", "0": dict(
            Type="Expression", LogicType="Question", QuestionID="QIDa",
            ChoiceLocator="q://QIDa/DisplayableQuestion/1",
            LeftOperand="q://QIDa/QuestionDisplayed", Operator="Displayed",
        )}
    }
    report = import_qsf(data, allocation_scope="test")
    assert any(d.feature == "DisplayLogic" for d in report.diagnostics)


@pytest.mark.parametrize("mixed", [False, True])
def test_balanced_sample_filters_before_counting_and_tracks_message_exposure(tmp_path, mixed):
    data = design()
    elements = data["SurveyElements"]
    draw = elements[-1]["Payload"]["Flow"][1]
    draw["EvenPresentation"] = True
    if mixed:
        draw["Flow"][3] = draw["Flow"][3]["Flow"][0]
    elements[1]["Payload"].update(QuestionType="DB", Selector="TB")
    elements[5]["Payload"]["DisplayLogic"] = {
        "Type": "BooleanExpression", "0": {"Type": "If", "0": dict(
            Type="Expression", LogicType="Question", QuestionID="QIDa",
            ChoiceLocator="q://QIDa/DisplayableQuestion/1",
            LeftOperand="q://QIDa/QuestionDisplayed", Operator="Displayed",
        )}
    }
    report = import_qsf(data, allocation_scope=str(tmp_path))
    assert [d.feature for d in report.diagnostics] == ["StimulusContext"]
    plan, = [a for a in report.assignments if a.get("kind") == "balanced_block_subset"]
    assert plan["allow_shortfall"] and plan["sample_size"] == 2
    path = tmp_path / "reopen.ep"
    report.survey.git.save(path, sync_coop=False)
    saved = Survey.git.load(path, sync_coop=False)
    for i, label in enumerate(["Many"] * 6 + ["One", "None eligible"]):
        a = run(saved, [(str(i), label, "")])[0].answer
        pool = set("012" if label == "Many" else "3" if label == "One" else "")
        if mixed:
            pool.add("3")
        assert set(a[plan["eligible_question"]]) == pool
        answer = a.get(plan["question"])
        chosen = answer.strip("|").split("|") if answer else []
        assert len(set(chosen)) == len(chosen) == min(len(pool), 2)
        assert set(chosen) <= pool
        assert {str(j) for j, name in enumerate("abcd") if a.get(name)} == set(chosen)
        assert bool(a.get("end")) == ("0" in chosen)
