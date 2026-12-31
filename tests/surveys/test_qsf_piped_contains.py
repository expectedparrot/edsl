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


def numeric_source(op="Contains", *, copy=False):
    data = source(op)
    elements = data["SurveyElements"]
    question = elements[0]["Payload"]
    question["QuestionID"] = elements[0]["PrimaryAttribute"] = "QID17"
    question["Validation"]["Settings"].update(
        Type="ContentType", ContentType="ValidNumber", ValidNumber={"Min": "0", "Max": "99999"}
    )
    elements[-2]["Payload"][0]["BlockElements"][0]["QuestionID"] = "QID17"
    flow = elements[-1]["Payload"]["Flow"]
    pipe = "${q://QID17/ChoiceTextEntryValue}"
    flow[2]["BranchLogic"]["0"]["0"]["RightOperand"] = pipe
    fields = flow[0]["EmbeddedData"]
    fields[0]["Value"] = "0012|0|34567"
    if copy:
        label = "Create New Field or Choose From Dropdown..."
        fields.insert(0, dict(
            Field=label, Description=label, VariableType="String", Type="Custom", Value=pipe
        ))
        flow.insert(1, flow.pop(0))
    return data


@pytest.mark.parametrize("op", ["Contains", "DoesNotContain"])
@pytest.mark.parametrize("copy", [True, False])
def test_numeric_entry_search_preserves_original_text(tmp_path, op, copy):
    report = import_qsf(numeric_source(op, copy=copy))
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    plan, = [a for a in report.assignments if a["kind"] == "numeric_entry_search"]
    assert plan["source_question"] == "code" and plan["source_id"] == "QID17"
    path = tmp_path / "numeric.ep"
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    assert survey["code"].question_type == "numerical"
    assert survey["code"].max_value == 99999
    snapshot = survey[plan["question"]]
    assert survey.question_names.index("code") < survey.question_names.index(plan["question"])
    for number, text in [(12, "0012"), (12, "12.00"), (12, None), (0, "0"), (0, None),
                         (34567, "34567"), (34567, "3.4567e4"), (None, None)]:
        prior = {"answer": number}
        if text is not None:
            prior["entered_text"] = text
        value = snapshot.answer_question_directly({"code": prior})["answer"]
        assert value == (text if text is not None else str(number) if number is not None else "")
        if copy:
            fields = report.assignments[0]["fields"]
            label = "Create New Field or Choose From Dropdown..."
            assert survey[fields[label]].answer_question_directly({"code": prior})["answer"] == value
        values = {"code.answer": number, "qsf_codes.answer": "0012|0|34567",
                  plan["question"] + ".answer": value}
        included = bool(value) and ((value in "0012|0|34567") == (op == "Contains"))
        assert survey.next_question(plan["question"], values).question_name == (
            "matched" if included else "everyone"
        )


@pytest.mark.parametrize("case", ["hidden", "later", "invalid_label", "bad_copy", "duplicate"])
def test_numeric_search_requires_a_proven_binding(case):
    data = numeric_source(copy=True)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    field = flow[1]["EmbeddedData"][0]
    if case == "hidden":
        flow[2]["BranchLogic"]["0"]["0"]["_HiddenExpression"] = True
    elif case == "later":
        flow.insert(2, flow.pop(0))
    elif case == "invalid_label":
        field["Description"] = "unrelated"
    elif case == "bad_copy":
        field["Value"] = "${q://QID18/ChoiceTextEntryValue}"
    else:
        flow.append(dict(flow[0], FlowID="FL_repeat"))
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
    assert not any(a["kind"] == "numeric_entry_search" for a in report.assignments)


def test_numeric_search_cli(tmp_path):
    import json
    from tests.test_cli_qsf import invoke

    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(numeric_source(copy=True)))
    result, receipt = invoke(path, tmp_path / "search.ep")
    assert result.exit_code == 0, result.output
    step, = receipt["data"]["numeric_entry_searches"]
    assert step["source_id"] == "QID17" and step["flow_id"] == "FL_search"
    assert step["source_question"] == "code" and step["question"] == "qsf_entry_text"


def test_model_run_uses_number_when_the_runner_has_no_keystrokes():
    from edsl import Model

    survey = import_qsf(numeric_source(copy=True)).survey

    def reply(user_prompt, system_prompt, files_list):
        return "12"

    result = survey.by(Model("test", func=reply)).run(
        cache=False, disable_remote_cache=True, disable_remote_inference=True,
        progress_bar=False, stop_on_exceptions=True,
    )[0]
    assert result.answer["code"] == 12
    assert result.answer["qsf_entry_text"] == "12"
    assert result.answer["matched"] == "12"
    assert "entered_text" not in survey["code"].to_dict()
