"""Submitted fixed-total amounts in confirmations and later allocations."""

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument


def allocation():
    data = instrument([["1", "2", "3"]])
    initial, local, confirm, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    for q in (initial, local):
        q.update(
            QuestionType="CS", Selector="VRTL", SubSelector="TX",
            Choices={"9": {"Display": "First"}, "2": {"Display": "Other"}},
            ChoiceOrder=["9", "2"],
            Validation={"Settings": {"Type": "ChoicesTotal", "ChoiceTotal": "100"}},
        )
    initial["DataExportTag"], local["DataExportTag"], confirm["DataExportTag"] = "fund", "area", "review"
    a = "q://QID1/ChoiceNumericEntryValue/2"
    b = "q://QID2/ChoiceNumericEntryValue/9"
    local["QuestionText"] = "Allocate ${" + a + "}% ($e{ " + a + " * 2 } dollars)"
    confirm.update(
        QuestionType="MC", Selector="SAVR", ChoiceOrder=["1", "2"],
        Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}},
        QuestionText=(
            "Summary<table><tr><td>Label</td><td>Value</td></tr>"
            "<tr><td>Share</td><td>$e{" + b + " *" + a + " /100*2}</td></tr>"
            "<tr><td></td><td>${" + b + "}</td></tr></table>Is this correct?"
        ),
    )
    elements = blocks[0]["BlockElements"]
    elements[1:2] = [{"Type": "Page Break"}, elements[1], {"Type": "Page Break"}]
    return data


@pytest.mark.parametrize("first", [[37, 63], {"Other": 63, "First": 37}, [{"Other": 63}, {"First": 37}]])
def test_percent_products_and_blank_table_cells_survive_save(first):
    report = import_qsf(allocation())
    assert not any(d.feature == "PipedText" for d in report.diagnostics)
    s = Survey.from_dict(report.survey.to_dict())
    context = {"fund": {"answer": first}, "area": {"answer": [25, 75]}}
    assert "Allocate 63% (126 dollars)" in s["area"].render(context).question_text
    assert "| Share | 31.5 |\n|  | 25 |\n\nIs this correct?" in s["review"].render(context).question_text
    for other, wanted in ((0, "0"), (None, "")):
        context["fund"]["answer"] = {"Other": other}
        assert f"| Share | {wanted} |" in s["review"].render(context).question_text


@pytest.mark.parametrize("fault", ["same_page", "wrong_id", "divide", "draw", "opaque"])
def test_unsupported_operands_are_left_in_review(fault):
    data = allocation()
    initial, _, confirm, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    if fault == "same_page":
        del blocks[0]["BlockElements"][1]
    elif fault == "wrong_id":
        confirm["QuestionText"] = confirm["QuestionText"].replace("Value/9", "Value/3")
    elif fault == "divide":
        confirm["QuestionText"] = confirm["QuestionText"].replace("/100", "/3")
    elif fault == "opaque":
        confirm["QuestionText"] = confirm["QuestionText"].replace("/100", "+unknown()")
    else:
        initial["Randomization"] = {"Type": "All"}
    assert any(d.feature == "PipedText" for d in import_qsf(data).diagnostics)
