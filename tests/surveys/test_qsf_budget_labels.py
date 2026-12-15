"""Text entry labels on fixed-total questions must never become answer IDs."""

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument


def source(same_page=False):
    pages = [["first", "second"], ["allocate"]]
    data = instrument([sum(pages, [])] if same_page else pages)
    data["SurveyElements"][2]["Payload"].update(
        QuestionType="CS", Selector="VRTL", SubSelector="TX",
        Choices={
            "2": {"Display": "${q://QIDsecond/ChoiceTextEntryValue}"},
            "9": {"Display": "${q://QIDfirst/ChoiceTextEntryValue}"},
        },
        ChoiceOrder=["9", "2"],
        Validation={"Settings": {"Type": "ChoicesTotal", "ChoiceTotal": "100", "EnforceRange": "OFF"}},
    )
    return data


@pytest.mark.parametrize("values", [("A", "B"), ("Same", "Same"), ("", ""), ("{{ x }}", "<b>**")])
def test_budget_answers_use_authored_ids_after_round_trip(values):
    report = import_qsf(source())
    assert {d.feature for d in report.diagnostics} == {"Validation", "CS"}
    budget = Survey.from_dict(report.survey.to_dict())["allocate"]
    rendered = budget.render({key: {"answer": v} for key, v in zip(["first", "second"], values)})
    assert rendered.question_options == ["choice_9", "choice_2"]
    assert rendered.option_labels == {"choice_9": values[0], "choice_2": values[1]}
    assert rendered._translate_answer_code_to_answer([20, 80], {}) == [{"choice_9": 20}, {"choice_2": 80}]


@pytest.mark.parametrize("case", ["same_page", "unknown", "draw", "image"])
def test_unavailable_or_nonliteral_budget_labels_stay_under_review(case):
    data = source(same_page=case == "same_page")
    item = data["SurveyElements"][2]["Payload"]
    if case == "unknown":
        item["Choices"]["2"]["Display"] = "${q://QIDabsent/ChoiceTextEntryValue}"
    if case == "draw":
        item["ChoiceRandomization"] = {"Type": "RandomizeAll"}
    if case == "image":
        item["Choices"]["9"]["Display"] += '<img src="unknown">'
    report = import_qsf(data)
    assert not any(p.get("kind") == "choice_keys" for p in report.assignments)
    assert any(d.feature == "PipedText" for d in report.diagnostics)
