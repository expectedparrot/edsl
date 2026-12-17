"""Numeric thresholds must use the draw and answer on the respondent's route."""

from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import randomizer
from tests.surveys.test_qsf_numeric_routing import source
from tests.surveys.test_qsf_piped_writes import write
from tests.surveys.test_qsf_random_integer_fields import with_fields


DRAW = "$e{ round( ${rand://float/0:3} , 2 ) }"


def test_round_after_scaling_and_preserve_siblings():
    data = with_fields(DRAW, [
        dict(Type="Custom", Field="second", Value="$e{round(${rand://float/-2.25:1.25},1)}"),
        dict(Type="Custom", Field="ticket", Value="${rand://int/1:4}"),
        dict(Type="Custom", Field="name", Value="Original"),
        dict(Type="Recipient", Field="contact"),
    ])
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    first, second = [a for a in report.assignments if a["kind"] == "rounded_draw"]
    survey = Survey.from_dict(report.survey.to_dict())
    assert first["draw"] != second["draw"]
    for a, expected in ((first, [0, 0, 1.5, 2.21, 3]), (second, [-2.3, -2.2, -0.5, 0.3, 1.2])):
        assert survey[a["draw"]].question_type == "random"
        assert [survey[a["question"]].answer_question_directly({a["draw"]: {"answer": value}})["answer"]
                for value in (0, 1e-7, 0.5, 0.735, 1 - 2**-53)] == expected
    assert survey["qsf_name"].answer_question_directly({})["answer"] == "Original"
    assert survey["qsf_contact"].answer_question_directly({"scenario": {"contact": "007"}})["answer"] == "007"
    assert survey["qsf_ticket"].answer_question_directly({"qsf_draw_ticket": {"answer": .5}})["answer"] == 3


@pytest.mark.parametrize("change", ["3:0", "1:1", "0:1e6", "0:nan", "0:3.000000001", "0:3},1)+round(${rand://float/0:3"])
def test_do_not_guess_invalid_bounds(change):
    report = import_qsf(with_fields(DRAW.replace("0:3", change)))
    assert not any(a.get("kind") == "rounded_draw" for a in report.assignments)


def setup_visits():
    data, test = source(op="GreaterThanOrEqual", value="${e://Field/price} ")
    elements = data["SurveyElements"]
    elements[1]["Payload"]["QuestionText"] = "Amount ${q://QIDtrips/ChoiceNumericEntryValue/2} costs ${e://Field/price}"
    flow = elements[-1]["Payload"]["Flow"]
    slider, check = flow

    def visit(key):
        cond = dict(Type="Expression", LogicType="EmbeddedField", LeftOperand=key,
                    Operator="EqualTo", RightOperand="rate")
        return dict(Type="Branch", FlowID="FL_" + key, Flow=[dict(slider, FlowID="FL_show_" + key)],
                    BranchLogic={"Type": "BooleanExpression", "0": {"Type": "If", "0": cond}})

    arms = [write(1, first="rate", second="other"), write(2, first="other", second="rate"),
            write(3, first="other", second="other")]
    flow[:] = [randomizer(arms, "FL_draw", SubSet=1, EvenPresentation=True), visit("first"),
               visit("second"), write(4, price=DRAW), check]
    return data, flow, test


def test_repeated_slider_uses_selected_visit_for_rule_and_prompt():
    data, _, _ = setup_visits()
    report = import_qsf(data, allocation_scope="week")
    assert not any(d.feature in {"Randomizer", "BranchLogic", "PipedText"} for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    check, = survey.rule_collection.applicable_rules(survey.question_names.index("other"), before_rule=True)
    for first, second, shown, amount in [
        ("rate", "other", True, "1.5"), ("other", "rate", False, "1.4"), ("other", "other", False, ""),
    ]:
        values = dict(qsf_first=first, qsf_second=second, qsf_price=1.5, trips_2=1.5, trips_3_2=1.4,
                      trips_7=99, trips_3_7=99)
        assert bool(check.evaluate(values)) != shown
        text = survey["other"].render({k: {"answer": v} for k, v in values.items()}).question_text
        assert text == f"Amount {amount} costs 1.5"
    assert not check.evaluate(dict(qsf_first="other", qsf_second="rate", qsf_price=1.5, trips_3_2=1.6))
    assert check.evaluate(dict(qsf_first="rate", qsf_second="other", qsf_price=1.5, trips_3_2=99))


@pytest.mark.parametrize("case", ["overlap", "extra", "future", "bad_row", "unknown_precision", "collision"])
def test_no_numeric_branch_without_proof(case):
    data, flow, test = setup_visits()
    if case == "overlap":
        flow[0]["Flow"][0]["EmbeddedData"][1]["Value"] = "rate"
    elif case == "extra":
        flow.append(dict(flow[1]["Flow"][0], FlowID="FL_unguarded"))
    elif case == "future":
        flow.append(flow.pop(2))
    elif case == "bad_row":
        test["ChoiceLocator"] = test["LeftOperand"] = "q://QIDtrips/ChoiceNumericEntryValue/9"
    elif case == "unknown_precision":
        flow[3]["EmbeddedData"][0]["Value"] = DRAW.replace("2 )", "9 )")
    else:
        flow.insert(0, write(0, PRICE="1"))
    report = import_qsf(data, allocation_scope="week")
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
