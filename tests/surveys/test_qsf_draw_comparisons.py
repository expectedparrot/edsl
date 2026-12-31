"""The contact formula and the comparison must use the same attempt's inputs."""

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument
from tests.surveys.test_qsf_stratified_allocation import branch


def declaration(operator):
    data = instrument([["entry"], ["followup"]])
    root = data["SurveyElements"][-1]["Payload"]
    first, later = root["Flow"]
    code = dict(Type="Custom", Field="code", Value="${rand://int/10000:99999}")
    column = dict(Type="Recipient", Field="panel")
    calc = dict(Type="Custom", Field="bucket", Value="$e{(${e://Field/panel}%17)*3}")
    gate = branch("QIDentry", 1, [later], "FL_gate")
    gate["BranchLogic"]["0"]["0"].update(
        Operator=operator, ChoiceLocator="q://QIDentry/ChoiceTextEntryValue", RightOperand="${e://Field/code}"
    )
    root["Flow"] = [dict(Type="EmbeddedData", FlowID="FL_codes", EmbeddedData=[code, column, calc]),
                    first, gate]
    return data, root


@pytest.mark.parametrize("operator", ["Contains", "DoesNotContain"])
def test_submitted_text_compares_to_saved_integer(operator):
    data, _ = declaration(operator)
    result = import_qsf(data)
    assert not any(d.feature == "BranchLogic" for d in result.diagnostics)
    survey = Survey.from_dict(result.survey.to_dict())
    assert survey["qsf_bucket"].answer_question_directly({"qsf_panel": {"answer": "19"}})["answer"] == "6"
    for text, present in [("x12345!", True), ("'12345'", True), ("1234", False), ("", False)]:
        answers = {"entry.answer": text, "qsf_code.answer": 12345}
        shown = survey.next_question("entry", answers) == survey["followup"]
        assert shown == (present == (operator == "Contains"))


@pytest.mark.parametrize("mutation", ["dependent", "unknown", "duplicate"])
def test_unsupported_declaration_keeps_comparison_unresolved(mutation):
    data, root = declaration("Contains")
    fields = root["Flow"][0]["EmbeddedData"]
    if mutation == "dependent":
        fields[-1]["Value"] = "$e{(${e://Field/code}%17)*3}"
    elif mutation == "unknown":
        fields[-1]["Value"] = "$e{invalid}"
    else:
        fields.append(dict(fields[0]))
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
    assert not any(p["kind"] == "random_integer" for p in report.assignments)
