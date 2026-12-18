"""Grade the answers from the sections served before this read."""

from copy import deepcopy
from itertools import product

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_rotation_scores import TOKEN, rotated
from tests.surveys.test_qsf_score_visits import retry_quiz


def sections(*, fixed=True, write=True):
    data = instrument([[key] for key in ("a", "b", "c", "d", "last", "report", "later")])
    elements = data["SurveyElements"]
    for element in elements[:7]:
        element["Payload"].update(
            QuestionType="MC", Selector="SAVR", Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}},
            ChoiceOrder=[1, 2], GradingData=[dict(ChoiceID="1", Grades={"SC_total": 2})],
        )
    elements[5]["Payload"] = dict(QuestionType="DB", Selector="TB", QuestionText="Points " + TOKEN,
                                  DataExportTag="report", QuestionID="QIDreport")
    flow = elements[-1]["Payload"]["Flow"]
    a, b, c, d, last, summary, later = flow

    def orders(key, x, y):
        return randomizer([
            dict(Type="Group", FlowID=key + "_1", Flow=[x, y]),
            dict(Type="Group", FlowID=key + "_2", Flow=[
                dict(y, FlowID=key + "_y"), dict(x, FlowID=key + "_x")]),
        ], name=key, SubSet=1, EvenPresentation=True)

    flow[:] = [orders("ab", a, b), orders("cd", c, d)]
    if fixed:
        flow.append(last)
    if write:
        flow.append(rotated(repeat=True)["SurveyElements"][-1]["Payload"]["Flow"][1])
    flow.extend([summary, later])
    return data


@pytest.mark.parametrize("fixed", [True, False])
@pytest.mark.parametrize("write", [True, False])
def test_allocations_and_fixed_inputs(fixed, write):
    source = sections(fixed=fixed, write=write)
    original = deepcopy(source)
    report = import_qsf(source, allocation_scope="two")
    assert source == original
    survey = Survey.from_dict(report.survey.to_dict())
    plan, = [p for p in report.assignments if "score_parts" in p]
    assert len(plan["fixed_inputs"]) == int(fixed)
    first, second = plan["score_parts"]
    score = plan["score_question"]
    assert score + ".answer" in survey["report"].question_text
    assert survey[score].answer_question_directly({})["answer"] == 0
    for x, y in product("01", repeat=2):
        context = {name: {"answer": "Yes"} for name in survey.question_names}
        for part, selected in ((first, x), (second, y)):
            context[part["allocation_question"]] = {"answer": selected}
            for name in part["rotation_inputs"][selected].values():
                context[name] = {"answer": "No"}
        # Inactive copies and future answers all carry full marks.
        assert survey[score].answer_question_directly(context)["answer"] == 2 * fixed
        del context[first["allocation_question"]]
        context[second["allocation_question"]] = {"answer": str(1 - int(y))}
        expected = 4 + 2 * fixed
        assert survey[score].answer_question_directly(context)["answer"] == expected
        if write:
            value = survey[plan["fields"]["points"]].answer_question_directly({score: {"answer": expected}})
            assert value["answer"] == str(expected) * 2


@pytest.mark.parametrize("fault", ["partial", "unbalanced", "condition", "malformed", "graded_write_in"])
def test_no_incomplete_totals(fault):
    data = sections()
    elements = data["SurveyElements"]
    draw = elements[-1]["Payload"]["Flow"][1]
    if fault == "partial":
        draw["Flow"][0]["Flow"].pop()
    elif fault == "unbalanced":
        draw["EvenPresentation"] = False
    elif fault == "condition":
        elements[0]["Payload"]["DisplayLogic"] = {"Type": "Unknown"}
    elif fault == "malformed":
        elements[0]["Payload"]["GradingData"][0]["Grades"]["SC_total"] = "wrong"
    else:
        elements[4]["Payload"]["Choices"]["1"]["TextEntry"] = "true"
    report = import_qsf(data, allocation_scope="two")
    assert not any(p.get("score_parts") for p in report.assignments)
    assert TOKEN in report.survey["report"].question_text


def test_prior_completed_block_in_prompt():
    data = sections()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[:] = [flow[2], flow[4], flow[5]]
    survey = import_qsf(data).survey
    assert "last.answer" in survey["report"].question_text
    assert "later.answer" not in survey["report"].question_text


def test_feedback_is_scoped_to_the_previous_attempt():
    data = retry_quiz()
    elements = data["SurveyElements"]
    elements[1]["Payload"].update(QuestionType="DB", Selector="TB", QuestionText="${gr://SC_test/Score}")
    flow = elements[-1]["Payload"]["Flow"]
    branch = flow[2]
    for index in (1, 2):
        branch["Flow"].insert(0, dict(Type="Block", ID="BL_1", FlowID=f"msg{index}"))
        branch = branch["Flow"][-1]
    flow.append(dict(Type="Block", ID="BL_1", FlowID="outside"))
    survey = import_qsf(data).survey
    for i, name in enumerate(("failed", "failed_2", "failed_3"), 1):
        assert survey[name].question_text == "{{ qsf_total" + str(i) + ".answer }}"
    assert "${gr:" in survey["failed_4"].question_text


@pytest.mark.parametrize("a,b,expected", [
    ("Yes", "Yes", "1.0"), ("No", "Yes", "2.0"), ("Yes", None, "0.0"),
    (None, "Yes", "2.0"), (None, None, ""), ("No", "No", ""),
])
def test_mean_counts_only_selected_scored_options(a, b, expected):
    data = sections()
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    flow[:] = [*flow[0]["Flow"][0]["Flow"], flow[4]]
    elements[0]["Payload"]["GradingData"][0]["Grades"]["SC_total"] = 0
    elements[5]["Payload"]["QuestionText"] = "Average [${gr://SC_total/WeightedMean}]"
    survey = Survey.from_dict(import_qsf(data).survey.to_dict())
    answers = {name: {"answer": value} for name, value in (("a", a), ("b", b)) if value is not None}
    assert survey["report"].render(answers).question_text == f"Average [{expected}]"
