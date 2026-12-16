"""Routing over authored labels, successive declarations and scenario text."""

from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from edsl.interop.qsf.treatment import field_predicate
from tests.surveys.test_qsf_piped_contains import source


def reload_survey(report, tmp_path):
    path = tmp_path / "routing.ep"
    report.survey.git.save(path)
    return Survey.git.load(path, sync_coop=False)


def test_numbered_root_declaration_keeps_literal(tmp_path):
    data = source()
    declaration, _, branch, _ = data["SurveyElements"][-1]["Payload"]["Flow"]
    declaration["EmbeddedData"][0]["Field"] = "Earlier study 2"
    branch["BranchLogic"]["0"]["0"]["LeftOperand"] = "Earlier study 2"
    original = deepcopy(data)
    report = import_qsf(data)
    assert original == data
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    write, = report.assignments
    assert set(write["fields"]) == {"Earlier study 2"}
    survey = reload_survey(report, tmp_path)
    name = write["fields"]["Earlier study 2"]
    value = survey[name].answer_question_directly({})["answer"]
    for code, expected in [("001", "matched"), ("missing", "everyone")]:
        assert survey.next_question("code", {name + ".answer": value, "code.answer": code}).question_name == expected


def test_last_ordered_value_wins_after_reload(tmp_path):
    data = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    later = deepcopy(flow[0])
    later["FlowID"] = "FL_replace"
    later["EmbeddedData"][0]["Value"] = "NEW"
    flow.insert(2, later)
    report = import_qsf(data)
    survey = reload_survey(report, tmp_path)
    first, second = [step["fields"]["codes"] for step in report.assignments]
    assert first != second
    rule, = survey.rule_collection.non_default_rules
    answers = {key + ".answer": survey[key].answer_question_directly({})["answer"] for key in (first, second)}
    assert rule.evaluate({**answers, "code.answer": "001"})
    assert not rule.evaluate({**answers, "code.answer": "NEW"})


@pytest.mark.parametrize("case", ["formula", "mixed_types", "metadata", "draw", "opaque"])
def test_cannot_assume_a_value_survives_an_unknown_write(case):
    data = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    later = deepcopy(flow[0])
    later["FlowID"] = "FL_other"
    field = later["EmbeddedData"][0]
    if case == "formula":
        field["Value"] = "$e{unknown}"
    elif case == "mixed_types":
        later["EmbeddedData"].append(dict(field, VariableType="Scale"))
    elif case == "metadata":
        field["Operation"] = "Increment"
    elif case == "opaque":
        later = {"Type": "WebService", "FlowID": "FL_service"}
    else:
        later = {"Type": "BlockRandomizer", "FlowID": "FL_draw", "SubSet": 1,
                 "EvenPresentation": True, "Flow": [later, {"Type": "Group", "FlowID": "FL_empty", "Flow": []}]}
    flow.insert(2, later)
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


@pytest.mark.parametrize("op", ["Contains", "DoesNotContain"])
def test_recipient_search_preserves_codes_and_blanks(tmp_path, op):
    data = source(op)
    declaration, _, branch, _ = data["SurveyElements"][-1]["Payload"]["Flow"]
    declaration["EmbeddedData"].append({"Field": "tag", "Type": "Recipient"})
    branch["BranchLogic"]["0"]["0"]["RightOperand"] = "${e://Field/tag}"
    report = import_qsf(data)
    survey = reload_survey(report, tmp_path)
    rule, = survey.rule_collection.non_default_rules
    codes = survey["qsf_codes"].answer_question_directly({})["answer"]
    for tag in ("001", "D'Angelo", "other", "", None):
        text = survey["qsf_tag"].answer_question_directly({"scenario": {"tag": tag}})["answer"]
        assert text == (tag or "")
        expected = bool(tag) and ((tag in codes) == (op == "Contains"))
        assert rule.evaluate({"qsf_codes.answer": codes, "qsf_tag.answer": text}) == (not expected)


@pytest.mark.parametrize("op", ["EqualTo", "NotEqualTo"])
def test_missing_named_arm_requires_a_known_unambiguous_domain(op):
    test = {"LeftOperand": "arm", "RightOperand": "stage_2", "Operator": op}
    domain = {"stage_1", "baseline"}
    fields = {"arm": ("assignment", domain)}
    assert field_predicate(test, fields, {}) is None
    expression = field_predicate(test, fields, {"arm": domain})
    assert expression == "{{ assignment.answer }} " + ("==" if op == "EqualTo" else "!=") + " 'stage_2'"
    for label in ("Stage_1", "01", "stage_1 ", "${e://Field/site}", ""):
        assert field_predicate(dict(test, RightOperand=label), fields, {"arm": domain}) is None
    assert field_predicate(dict(test, IgnoreCase=True), fields, {"arm": domain}) is None


def mixed_lookup():
    data = source()
    question = data["SurveyElements"][0]
    question["PrimaryAttribute"] = question["Payload"]["QuestionID"] = "QID1"
    data["SurveyElements"][-2]["Payload"][0]["BlockElements"][0]["QuestionID"] = "QID1"
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[0], flow[1] = flow[1], flow[0]
    flow[1]["EmbeddedData"].append({
        "Field": "tag", "Type": "Custom", "Value": "${q://QID1/ChoiceTextEntryValue}",
    })
    flow[2]["BranchLogic"]["0"]["0"]["RightOperand"] = "${e://Field/tag}"
    return data, flow


def test_answer_copy_and_literal_in_one_declaration(tmp_path):
    data, _ = mixed_lookup()
    report = import_qsf(data)
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    write, = report.assignments
    assert write["kind"] == "answer_text_write"
    assert write["answer_inputs"] == {"QID1": "code"}
    survey = reload_survey(report, tmp_path)
    rule, = survey.rule_collection.non_default_rules
    codes = survey["qsf_codes"].answer_question_directly({})["answer"]
    for code in ("001", "absent", "", None, "{{ 2 + 2 }}"):
        tag = survey["qsf_tag"].answer_question_directly({"code": {"answer": code}})["answer"]
        assert tag == (code or "")
        assert rule.evaluate({"qsf_codes.answer": codes, "qsf_tag.answer": tag}) == (code != "001")


@pytest.mark.parametrize("change", ["formula", "late", "self"])
def test_unresolved_mixed_declarations_stay_in_review(change):
    data, flow = mixed_lookup()
    if change == "late":
        flow[0], flow[1] = flow[1], flow[0]
    else:
        flow[1]["EmbeddedData"][1]["Value"] = (
            "$e{unsupported}" if change == "formula" else "${e://Field/codes}"
        )
    report = import_qsf(data)
    assert not report.assignments
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


@pytest.mark.parametrize("op", ["Contains", "DoesNotContain"])
def test_early_recipient_check_survives_later_literal_replacement(op):
    data = source(op)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[0]["EmbeddedData"] = [{"Field": "codes", "Type": "Recipient"}]
    flow[2]["BranchLogic"]["0"]["0"]["RightOperand"] = "2"
    flow.insert(3, dict(Type="EmbeddedData", FlowID="FL_stamp",
                        EmbeddedData=[dict(Type="Custom", Field="codes", Value="2")]))
    report = import_qsf(data)
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    read, write = [a["fields"]["codes"] for a in report.assignments]
    assert read != write
    for value in ("12", "1", "02", "", None):
        incoming = survey[read].answer_question_directly({"scenario": {"codes": value}})["answer"]
        later = survey[write].answer_question_directly({})["answer"]
        assert later == "2"
        answers = {read: incoming, write: later}
        expected = "matched" if (("2" in (value or "")) == (op == "Contains")) else write
        assert survey.next_question("code", answers).question_name == expected
    # An unknown third write breaks the proof of which versions exist.
    flow.insert(2, dict(Type="EmbeddedData", FlowID="FL_other",
                        EmbeddedData=[dict(Type="Custom", Field="codes", Value="$e{unknown}")]))
    assert any(d.feature == "BranchLogic" for d in import_qsf(data).diagnostics)
