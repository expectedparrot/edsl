"""Numeric field copies, conditional overwrites and comparisons after reload."""

import json
import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_entry_conditions import source
from tests.surveys.test_qsf_slider_fields import slider_source


def field_comparison():
    data = source("GreaterThanOrEqual", "1", numeric=True)
    elements = data["SurveyElements"]
    elements[0]["PrimaryAttribute"] = elements[0]["Payload"]["QuestionID"] = "QID1"
    elements[-2]["Payload"][0]["BlockElements"][0]["QuestionID"] = "QID1"
    flow = elements[-1]["Payload"]["Flow"]
    flow[1]["BranchLogic"]["0"]["0"] = {
        "Type": "Expression", "LogicType": "EmbeddedField",
        "LeftOperand": "bid", "Operator": "GreaterThanOrEqual",
        "RightOperand": "${e://Field/offer}",
    }
    flow.insert(1, {
        "Type": "EmbeddedData", "FlowID": "FL_copy",
        "EmbeddedData": [{"Type": "Custom", "Field": "bid", "Value": "${q://QID1/ChoiceTextEntryValue}"}],
    })
    flow.insert(2, {
        "Type": "EmbeddedData", "FlowID": "FL_offer",
        "EmbeddedData": [{"Type": "Custom", "Field": "offer", "Value": "10"}],
    })
    return data, flow


@pytest.mark.parametrize("display", [False, True])
def test_copy_and_compare_prior_numbers(tmp_path, display):
    data, flow = field_comparison()
    if display:
        data["SurveyElements"][1]["Payload"]["DisplayLogic"] = flow[3]["BranchLogic"]
        flow[3] = flow[3]["Flow"][0]
    report = import_qsf(data)
    assert not any(d.feature in ("BranchLogic", "DisplayLogic", "EmbeddedData") for d in report.diagnostics)
    path = str(tmp_path / "fields.ep")
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    for bid, expected in [(0, False), (9.5, False), (10, True), (10.5, True), (None, False)]:
        value = survey["qsf_bid"].answer_question_directly({"entry": {"answer": bid}})["answer"]
        assert value == (str(bid) if bid is not None else "")
        next_item = survey.next_question(
            "qsf_offer", {"qsf_bid.answer": value, "qsf_offer.answer": "10"}
        )
        assert next_item.question_name == ("matched" if expected else "everyone")


@pytest.mark.parametrize("case", ["late", "text", "unknown", "hidden", "bad_threshold", "repeated"])
def test_unknown_operand_stays_under_review(case):
    data, flow = field_comparison()
    if case == "late":
        flow.append(flow.pop(2))
    elif case == "text":
        del data["SurveyElements"][0]["Payload"]["Validation"]
    elif case == "unknown":
        flow[3]["BranchLogic"]["0"]["0"]["RightOperand"] = "${e://Field/unknown}"
    elif case == "hidden":
        flow[3]["BranchLogic"]["0"]["0"]["_HiddenExpression"] = True
    elif case == "bad_threshold":
        flow[2]["EmbeddedData"][0]["Value"] = "10 mm"
    else:
        flow.append(dict(flow[0], FlowID="FL_again"))
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def slider_score():
    data, write = slider_source()
    for element in data["SurveyElements"][:2]:
        element["Payload"]["Configuration"]["NumDecimals"] = "0"
    slider = data["SurveyElements"][0]["Payload"]
    slider["Choices"]["11"] = {"Display": "Reversed"}
    slider["ChoiceOrder"] = ["11", "1"]
    write["EmbeddedData"] = [{
        "Field": "score", "Type": "Custom",
        "Value": "$e{ ( q://QID1/ChoiceNumericEntryValue/1 + 100 - q://QID1/ChoiceNumericEntryValue/11 + q://QID2/ChoiceNumericEntryValue/1 ) / 300 }",
    }]
    test = data["SurveyElements"][-1]["Payload"]["Flow"][-1]["BranchLogic"]["0"]["0"]
    test.update(LeftOperand="score", Operator="GreaterThan", RightOperand=".95")
    return data, write


def test_saved_slider_score_tracks_row_ids_and_fractional_cutoff():
    data, _ = slider_score()
    report = import_qsf(data)
    plan, = report.assignments
    assert plan["row_inputs"]["score"] == {
        "q://QID1/ChoiceNumericEntryValue/1": "a_1",
        "q://QID1/ChoiceNumericEntryValue/11": "a_11",
        "q://QID2/ChoiceNumericEntryValue/1": "b",
    }
    saved = Survey.from_dict(report.survey.to_dict())
    for reverse in [14, 15, 16]:
        ctx = {"a_1": {"answer": 100}, "a_11": {"answer": reverse}, "b": {"answer": 100}}
        score = saved["qsf_score"].answer_question_directly(ctx)["answer"]
        assert score == (300 - reverse) / 300
        skip, = saved.rule_collection.applicable_rules(saved.question_names.index("follow"), before_rule=True)
        assert bool(skip.evaluate({"qsf_score.answer": score})) == (reverse >= 15)


@pytest.mark.parametrize("bad", ["0", "-3", "3.5", "3 + 1", "3 }{{ 1"])
def test_invalid_divisor_never_installs_a_score(bad):
    data, write = slider_score()
    row = write["EmbeddedData"][0]
    row["Value"] = row["Value"].replace("300", bad)
    report = import_qsf(data)
    assert not report.assignments
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_cli_reports_slider_sources(tmp_path):
    from tests.test_cli_qsf import invoke

    data, _ = slider_score()
    path = tmp_path / "score.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "score.ep")
    assert result.exit_code == 0, result.output
    plan, = receipt["data"]["slider_row_scores"]
    assert plan["row_inputs"]["score"]["q://QID1/ChoiceNumericEntryValue/11"] == "a_11"


@pytest.mark.parametrize("op,left,right,match", [
    ("LessThan", "9", "10", True),
    ("LessThan", "10", "9", False),
    ("LessThanOrEqual", 0, "0", True),
    ("GreaterThan", "1.2", 0, True),
    ("GreaterThanOrEqual", "1", "1", True),
    ("GreaterThanOrEqual", "0", "", False),
    ("LessThanOrEqual", "", 0, False),
    ("GreaterThanOrEqual", "0", None, False),
    ("LessThanOrEqual", None, 0, False),
])
def test_saved_ordered_rule_uses_numeric_values_or_skips(op, left, right, match):
    from edsl.interop.qsf.treatment import ordered_operands
    from edsl import QuestionFreeText

    items = [QuestionFreeText(question_name=n, question_text=n) for n in ("lhs", "rhs", "detail", "end")]
    survey = Survey(items)
    survey.add_skip_rule("detail", "not (" + ordered_operands("lhs", op, "rhs") + ")")
    saved = Survey.from_dict(survey.to_dict())
    answers = {name + ".answer": value for name, value in [("lhs", left), ("rhs", right)] if value is not None}
    assert saved.next_question("rhs", answers).question_name == ("detail" if match else "end")


def test_ordered_cutoff_can_be_a_literal_after_copy():
    data, flow = field_comparison()
    test = flow[3]["BranchLogic"]["0"]["0"]
    test["RightOperand"] = "0.75"
    report = import_qsf(data)
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    saved = Survey.from_dict(report.survey.to_dict())
    for bid, target in [("0.74", "everyone"), ("0.75", "matched")]:
        assert saved.next_question("qsf_offer", {"qsf_bid.answer": bid}).question_name == target
    test["RightOperand"] = "0.75 or True"
    assert any(d.feature == "BranchLogic" for d in import_qsf(data).diagnostics)
