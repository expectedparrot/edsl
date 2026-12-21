"""Cross-page amounts must follow the saved IDs and the latest field version."""

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from edsl.utilities.jinja import budget_amount
from tests.surveys.test_qsf_native_randomization import instrument
from tests.surveys.test_qsf_piped_writes import write


def example():
    data = instrument([["pay"], ["statement"]])
    pay, statement = data["SurveyElements"][:2]
    pay["Payload"].update(
        QuestionType="CS",
        Selector="VRTL",
        SubSelector="TX",
        Choices={
            "2": {"Display": "Other"},
            "9": {"Display": "Rate $e{${e://Field/rate}*100}%"},
        },
        ChoiceOrder=["9", "2"],
        ClarifyingSymbolType="Before",
        ClarifyingSymbol="$",
        Validation={
            "Settings": {"Type": "ChoicesTotal", "ChoiceTotal": "${e://Field/total}"}
        },
    )
    statement["Payload"].update(
        QuestionType="DB",
        Selector="TB",
        QuestionText="Remaining $e{round(${e://Field/due}/${e://Field/base},2)}",
    )
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.insert(
        0, write(0, total="100", rate=".125", base="$e{5-3}", draw="${rand://int/1:9}")
    )
    locator = "q://QIDpay/ChoiceNumericEntryValue/9"
    flow.insert(
        2, write(1, due="$e{round((80-${" + locator + "})*(1+${e://Field/rate}),0)}")
    )
    flow.insert(
        3,
        {
            "Type": "Branch",
            "FlowID": "FL_if",
            "Flow": [write(2, due="12")],
            "BranchLogic": {
                "Type": "BooleanExpression",
                "0": {
                    "Type": "If",
                    "0": {
                        "Type": "Expression",
                        "LogicType": "Question",
                        "QuestionID": "QIDpay",
                        "LeftOperand": locator,
                        "ChoiceLocator": locator,
                        "Operator": "Empty",
                    },
                },
            },
        },
    )
    return data, flow


@pytest.mark.parametrize(
    "answer,expected",
    [
        ([{"choice_2": 40}, {"choice_9": 60}], "11.5"),
        ([60, 40], "11.5"),
        ({"choice_2": 100, "choice_9": 0}, "45"),
        ([{"choice_2": 100}], "6"),
        (None, "6"),
    ],
)
def test_calculation_after_reload(answer, expected):
    data, _ = example()
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    assert [a["kind"] for a in report.assignments].count("budget_calculation") == 3
    assert any(a["kind"] == "random_integer" for a in report.assignments)
    context = {}
    for q in survey.questions:
        if q.question_type == "compute":
            context[q.question_name] = q.answer_question_directly(context)
        elif q.question_type == "random":
            context[q.question_name] = {"answer": 0.5}
        elif q.question_type == "budget":
            assert q.budget_sum == 100
            assert q.render(context).option_labels["choice_9"] == "Rate 12.5%"
            assert "dollars" in q.question_text
            if answer is not None:
                context["pay"] = {"answer": answer}
    assert survey["statement"].render(context).question_text == "Remaining " + expected


@pytest.mark.parametrize(
    "bad",
    [
        "round(5/0,2)",
        "round(5/${e://Field/due},2)",
        "round(5,9)",
        "7/3",
        "1|float",
        "random()",
        "1+2x",
        "${e://Field/unbound}",
        "1+" * 60 + "0",
    ],
)
def test_unsupported_formula_cannot_replace_a_valid_write(bad):
    data, flow = example()
    flow.insert(-1, write(3, due="$e{" + bad + "}"))
    report = import_qsf(data)
    assert not any(
        a.get("flow_id") == "FL_write_3" and a["kind"] == "budget_calculation"
        for a in report.assignments
    )
    assert any(d.feature in ("PipedText", "EmbeddedData") for d in report.diagnostics)


@pytest.mark.parametrize(
    "case", ["metadata", "future", "unknown", "hidden", "missing_rhs"]
)
def test_ambiguous_sources_do_not_bind(case):
    data, flow = example()
    action = flow[2]["EmbeddedData"][0]
    test = flow[3]["BranchLogic"]["0"]["0"]
    if case == "metadata":
        action["DataVisibility"] = {"Private": True}
    elif case == "future":
        flow[1], flow[2] = flow[2], flow[1]
    elif case == "unknown":
        action["Value"] = action["Value"].replace("/9}", "/8}")
    elif case == "hidden":
        test["_HiddenExpression"] = True
    else:
        test.update(Operator="LessThan", RightOperand="")
    report = import_qsf(data)
    assert not any(a.get("branch_flow_id") == "FL_if" for a in report.assignments)
    assert any(
        d.feature in ("PipedText", "EmbeddedData", "BranchLogic")
        for d in report.diagnostics
    )


@pytest.mark.parametrize(
    "invalid", [True, -2, "NaN", None, [1, {}], [{"x": 1}, {"x": 2}]]
)
def test_invalid_amount_is_never_used_as_zero(invalid):
    assert (
        budget_amount(invalid if isinstance(invalid, list) else {"x": invalid}, "x", 0)
        == ""
    )


def test_slider_with_visible_sum_and_write_in():
    from tests.surveys.test_qsf_budget_labels import shuffled_budget

    data, raw = shuffled_budget()
    raw.pop("SubSelector")
    raw.pop("Randomization")
    raw.update(Selector="HSLIDER")
    raw["Choices"]["2"]["TextEntry"] = "true"
    raw["Configuration"].update(ShowValue=True, CustomStart=False)
    assert import_qsf(data).questions[-1]["row_text_questions"] == {
        "2": "allocate_text_2"
    }
    raw["Configuration"]["CustomStart"] = True
    assert "allocate" not in import_qsf(data).survey.question_names


def test_cli_reports_versions_in_source_order(tmp_path):
    import json
    from tests.test_cli_qsf import invoke

    source = tmp_path / "budget.qsf"
    source.write_text(json.dumps(example()[0]))
    result, receipt = invoke(source, tmp_path / "budget.ep")
    assert result.exit_code == 0, result.output
    versions = receipt["data"]["budget_calculations"]
    assert [a["flow_id"] for a in versions] == [
        "FL_write_0",
        "FL_write_1",
        "FL_write_2",
    ]
    assert versions[1]["fields"]["due"] != versions[2]["fields"]["due"]
    assert versions[2]["branch_flow_id"] == "FL_if"


@pytest.mark.parametrize("incoming,applied", [
    ("02", True), (2, True), ("2.01", True), ("1.99", False),
    ("", False), ("NaN", False), (True, False), (None, False),
])
def test_compare_contact_text_only_as_a_numeric_predicate(incoming, applied):
    data, flow = example()
    flow[3]["BranchLogic"]["0"]["0"] = dict(
        Type="Expression", LogicType="EmbeddedField", LeftOperand="band",
        Operator="GreaterThanOrEqual", RightOperand="2",
    )
    report = import_qsf(data)
    branch, = [a for a in report.assignments if a.get("branch_flow_id") == "FL_if"]
    assert branch["comparison_inputs"] == {"band": "qsf_band"}
    survey = Survey.from_dict(report.survey.to_dict())
    context = {"scenario": {"band": incoming, "Band": "99"}, "pay": {"answer": [60, 40]},
               "qsf_draw_draw": {"answer": .5}}
    for q in survey.questions:
        if q.question_type == "compute":
            context[q.question_name] = q.answer_question_directly(context)
    assert context[branch["fields"]["due"]]["answer"] == (12 if applied else 23)


def field_comparison(field, operator, right):
    return dict(Type="Expression", LogicType="EmbeddedField", LeftOperand=field,
                Operator=operator, RightOperand=right)


@pytest.mark.parametrize("operator", ["GreaterThan", "GreaterThanOrEqual", "LessThan", "LessThanOrEqual"])
@pytest.mark.parametrize("join,expected", [("And", 23), ("Or", 12)])
def test_explicit_blank_is_only_a_nonmatching_term(operator, join, expected):
    data, flow = example()
    group = flow[3]["BranchLogic"]["0"]
    group["0"] = field_comparison("total", operator, "")
    group["1"] = dict(field_comparison("total", "GreaterThan", "50"), Conjuction=join)
    report = import_qsf(data)
    branch, = [a for a in report.assignments if a.get("branch_flow_id") == "FL_if"]
    assert branch["blank_thresholds"] == [dict(field="total", operator=operator, right_operand="")]
    assert any(d.source_id == "FL_if" and d.feature == "BlankBudgetThreshold" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    context = {"pay": {"answer": [60, 40]}, "qsf_draw_draw": {"answer": .5}}
    for q in survey.questions:
        if q.question_type == "compute":
            context[q.question_name] = q.answer_question_directly(context)
    assert context[branch["fields"]["due"]]["answer"] == expected
    assert survey["statement"].render(context).question_text == ("Remaining 11.5" if join == "And" else "Remaining 6")


@pytest.mark.parametrize("fault", ["missing", "null", "space", "equality", "contact", "hidden", "invalid_sibling"])
def test_blank_threshold_never_repairs_unbound_or_malformed_conditions(fault):
    data, flow = example()
    group = flow[3]["BranchLogic"]["0"]
    term = group["0"] = field_comparison("total", "GreaterThanOrEqual", "")
    if fault == "missing":
        del term["RightOperand"]
    elif fault == "null":
        term["RightOperand"] = None
    elif fault == "space":
        term["RightOperand"] = " "
    elif fault == "equality":
        term["Operator"] = "EqualTo"
    elif fault == "hidden":
        term["_HiddenExpression"] = True
    elif fault == "contact":
        term["LeftOperand"] = "not_a_numeric_field"
    else:
        group["1"] = dict(field_comparison("total", "LessThan", "unbound"), Conjuction="And")
    report = import_qsf(data)
    assert not any(a.get("blank_thresholds") for a in report.assignments)
    assert not any(d.feature == "BlankBudgetThreshold" for d in report.diagnostics)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


@pytest.mark.parametrize("threshold,expected", [("", 23), ("0", 12)])
def test_cli_distinguishes_zero_from_a_blank_budget_threshold(tmp_path, threshold, expected):
    import json
    from tests.test_cli_qsf import invoke

    data, flow = example()
    flow[3]["BranchLogic"]["0"]["0"] = field_comparison("total", "GreaterThan", threshold)
    source = tmp_path / "budget.qsf"
    source.write_text(json.dumps(data))
    result, receipt = invoke(source, tmp_path / "budget.ep")
    assert result.exit_code == 0, result.output
    update = receipt["data"]["budget_calculations"][-1]
    assert update.get("blank_thresholds", []) == (
        [] if threshold else [{"field": "total", "operator": "GreaterThan", "right_operand": ""}]
    )
    survey = import_qsf(data).survey
    context = {"pay": {"answer": [60, 40]}, "qsf_draw_draw": {"answer": .5}}
    for q in survey.questions:
        if q.question_type == "compute":
            context[q.question_name] = q.answer_question_directly(context)
    assert context[update["fields"]["due"]]["answer"] == expected
