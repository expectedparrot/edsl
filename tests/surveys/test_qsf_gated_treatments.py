"""A balanced draw belongs to its own moving section and eligibility gate."""

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer


def write(name, **fields):
    return {
        "Type": "EmbeddedData", "FlowID": name,
        "EmbeddedData": [
            {"Field": key, "Value": value, "Type": "Custom"} for key, value in fields.items()
        ],
    }


def example():
    source = instrument([["left"], ["right"]])
    root = source["SurveyElements"][-1]["Payload"]
    sections = []
    for i, page in enumerate(root["Flow"]):
        prompt = source["SurveyElements"][i]["Payload"]
        prompt.update(
            QuestionType="DB", Selector="TB",
            QuestionText=f"Read <b>the ${{e://Field/label{i}}} card</b>",
            QuestionText_Unsafe=f"Old ${{e://Field/label{1-i}}}",
        )
        arms = [
            write(f"red{i}", **{f"label{i}": '<span style="color:#cc0000;">red</span>',
                                f"variant{i}": "${rand://int/2:4}"}),
            write(f"blue{i}", **{f"label{i}": "blue"}),
        ]
        sections.append({
            "Type": "Group", "FlowID": f"group{i}",
            "Flow": [
                write(f"prefix{i}", **{f"order{i}": "${rand://int/1:5}"}),
                randomizer(arms, f"draw{i}", SubSet=1, EvenPresentation=True), page,
            ],
        })
    root["Flow"] = [randomizer(sections)]
    return source, sections


def test_move_draw_and_question_together():
    report = import_qsf(example()[0], allocation_scope="study")
    survey = Survey.from_dict(report.survey.to_dict())
    shuffle = report.assignments[-1]
    plans = [p for p in report.assignments if p.get("shuffled_in")]
    assert len(plans) == len({p["state_id"] for p in plans}) == 2
    for i, plan in enumerate(plans):
        members = shuffle["blocks"][shuffle["treatment_sections"][f"draw{i}"]]
        draw = plan["question"]
        number = plan["alternatives"][0]["integer_fields"][f"variant{i}"]
        integer, = [p for p in report.assignments if p.get("question") == number]
        assert f"{draw}.answer" in integer["skip_if"]
        assert members.index(draw) < members.index(integer["draw"]) < members.index(number)
        assert members[-1] == ("left", "right")[i]
        for choice, value in enumerate(["*red*", "blue"]):
            question = survey[members[-1]].render({draw: {"answer": str(choice)}})
            assert question.question_text == f"Read **the {value} card**"
        assert "#cc0000" in str(report.humanize_schema)


@pytest.mark.parametrize("problem", ["shared", "sibling", "unknown", "bounds", "style", "duplicate"])
def test_reject_before_reserving_any_section(problem):
    source, sections = example()
    prefix, draw, page = sections[1]["Flow"]
    fields = draw["Flow"][0]["EmbeddedData"]
    if problem == "shared":
        prefix["EmbeddedData"][0]["Field"] = "order0"
    elif problem == "sibling":
        source["SurveyElements"][1]["Payload"]["QuestionText"] += " ${e://Field/order0}"
    elif problem == "unknown":
        draw["Metadata"] = "unsupported"
    elif problem == "bounds":
        fields[1]["Value"] = "${rand://int/5:1}"
    elif problem == "style":
        draw["Flow"][1]["EmbeddedData"][0]["Value"] = "<em>plain</em>"
    elif problem == "duplicate":
        prefix["FlowID"] = "prefix0"
    report = import_qsf(source, allocation_scope="study")
    assert not any(p.get("shuffled_in") for p in report.assignments)
    assert any(d.feature == "Randomizer" and d.source_id == "FL_order" for d in report.diagnostics)


def test_skipped_section_checks_missing_draw_before_reading_its_value():
    source, sections = example()
    for section in sections:
        section.update(Type="Branch", BranchLogic={
            "Type": "BooleanExpression", "0": {"Type": "If", "0": {
                "Type": "Expression", "LogicType": "BooleanValue", "Value": "False",
            }},
        })
    source["SurveyElements"][0]["Payload"]["DisplayLogic"] = {
        "Type": "BooleanExpression", "0": {"Type": "If", "0": {
            "Type": "Expression", "LogicType": "EmbeddedField", "LeftOperand": "order0",
            "Operator": "EqualTo", "RightOperand": "1",
        }},
    }
    report = import_qsf(source, allocation_scope="study")
    assert not any(d.feature in ("DisplayLogic", "Randomizer") for d in report.diagnostics)
    survey = report.survey
    rule, = [r for r in survey.rule_collection
             if r.current_q == survey.question_names.index("left") and r.before_rule]
    assert "if qsf_order0 and" in rule.expression
