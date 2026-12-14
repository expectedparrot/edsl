import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument


def source(op="Contains", required=True):
    data = instrument([("code",), ("matched",), ("everyone",)])
    elements = data["SurveyElements"]
    elements[0]["Payload"]["Validation"] = {"Settings": {"ForceResponse": "ON" if required else "OFF"}}
    flow = elements[-1]["Payload"]["Flow"]
    flow[1] = {
        "Type": "Branch", "FlowID": "FL_search", "Flow": [flow[1]], "BranchLogic": {
            "Type": "BooleanExpression", "0": {"Type": "If", "0": {
                "Type": "Expression", "LogicType": "EmbeddedField", "LeftOperand": "codes",
                "Operator": op, "RightOperand": "${q://QIDcode/ChoiceTextEntryValue}",
                "_HiddenExpression": False,
            }}
        },
    }
    flow.insert(0, {"Type": "EmbeddedData", "FlowID": "FL_data", "EmbeddedData": [
        {"Field": "codes", "Type": "Custom", "Value": "A001|D'Angelo|C\\8"},
    ]})
    return data


@pytest.mark.parametrize("op", ["Contains", "DoesNotContain"])
@pytest.mark.parametrize("required", [True, False])
def test_saved_branch_compares_the_two_strings(tmp_path, op, required):
    report = import_qsf(source(op, required))
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    path = tmp_path / "lookup.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    field = survey.questions[0]
    field_value = field.answer_question_directly({})["answer"]
    for code in ("001", "D'Angelo", "C\\8", "a001", "not listed", "", None):
        answers = {field.question_name + ".answer": field_value, "code.answer": code}
        included = bool(code) and ((code in field_value) == (op == "Contains"))
        assert survey.next_question("code", answers).question_name == (
            "matched" if included else "everyone"
        )


def test_unresolved_needle_remains_in_review():
    data = source(required=False)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[2]["BranchLogic"]["0"]["0"]["RightOperand"] = "${q://unknown/ChoiceTextEntryValue}"
    assert any(d.feature == "BranchLogic" for d in import_qsf(data).diagnostics)


@pytest.mark.parametrize("spelling", ["Field", "field"])
def test_bound_embedded_needle_and_missing_input(spelling):
    data = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[0]["EmbeddedData"].append({"Field": "tag", "Type": "Custom", "Value": "001"})
    flow[2]["BranchLogic"]["0"]["0"]["RightOperand"] = "${e://" + spelling + "/tag}"
    report = import_qsf(data)
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    rule, = report.survey.rule_collection.non_default_rules
    assert not rule.evaluate({"qsf_codes.answer": "AB001", "qsf_tag.answer": "001"})
    assert rule.evaluate({"qsf_codes.answer": "AB001", "qsf_tag.comment": "unanswered"})


def test_empty_editor_flag_allows_a_contact_haystack_but_hidden_tests_stay_unresolved():
    data = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.pop(0)
    test = flow[1]["BranchLogic"]["0"]["0"]
    test["_HiddenExpression"] = ""
    report = import_qsf(data)
    assert report.assignments[0]["kind"] == "contact_scenario_input"
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    rule, = report.survey.rule_collection.non_default_rules
    assert not rule.evaluate({"qsf_codes.answer": "P001", "code.answer": "001"})
    assert rule.evaluate({"qsf_codes.answer": "", "code.answer": "001"})
    test["_HiddenExpression"] = True
    assert any(d.feature == "BranchLogic" for d in import_qsf(data).diagnostics)


def location_source():
    data = source()
    data["SurveyElements"][0]["Payload"].pop("Validation")
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[0]["EmbeddedData"].append({"Field": "tag", "Type": "Custom", "Value": "${loc://IPAddress}"})
    flow[2]["BranchLogic"]["0"]["0"]["RightOperand"] = "${e://Field/tag}"
    return data


def test_explicit_location_copy_reads_only_the_provided_string(tmp_path):
    from copy import deepcopy

    data = location_source()
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    assert [d.feature for d in report.diagnostics] == ["LocationInput"]
    plan, = [a for a in report.assignments if a["kind"] == "location_alias"]
    name = plan["fields"]["tag"]
    column = plan["scenario_fields"]["tag"]
    path = tmp_path / "check.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    rule, = survey.rule_collection.non_default_rules
    values = {}
    for value in ["001", "D'Angelo", "{{ code }}", "", None]:
        row = {column: value} if value is not None else {}
        for question in survey.questions[:2]:
            values[question.question_name + ".answer"] = question.answer_question_directly(
                {"scenario": row}
            )["answer"]
        assert values[name + ".answer"] == (value or "")
        assert rule.evaluate(values) == (value not in ["001", "D'Angelo"])


@pytest.mark.parametrize("case", ["hidden", "duplicate", "unknown", "prompt_only"])
def test_location_alias_does_not_assume_unproven_inputs(case):
    data = location_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    field = flow[0]["EmbeddedData"][-1]
    if case == "hidden":
        field["DataVisibility"] = "Private"
    elif case == "duplicate":
        flow.append(dict(flow[0], FlowID="FL_again"))
    elif case == "unknown":
        field["Value"] = "${loc://Unknown}"
    else:
        flow.pop(2)
        data["SurveyElements"][0]["Payload"]["QuestionText"] = "Tag ${e://Field/tag}"
    report = import_qsf(data)
    assert not any(a["kind"] == "location_input" for a in report.assignments)
