from copy import deepcopy
import json

import pytest
from click.testing import CliRunner

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_numeric_routing import source


def study():
    data, term = source(op="GreaterThanOrEqual", value="2")
    data["SurveyEntry"] = {"SurveyID": "SV_test"}
    slider, message = (x["Payload"] for x in data["SurveyElements"][:2])
    slider.pop("Randomization")
    slider["Choices"].pop("7")
    slider["ChoiceOrder"] = ["2"]
    locator = "q://QIDold/ChoiceNumericEntryValue/2"
    term.update(QuestionID="QIDold", QuestionIDFromLocator="QIDold", LeftOperand=locator, ChoiceLocator=locator)
    text = "Amount: ${" + locator + "}"
    message.update(QuestionType="DB", Selector="TB", QuestionText=text,
                   Language={"IT": {"QuestionText": text.replace("Choice", "Chioce")}})
    return data


def confirmed(data):
    manifest = import_qsf(data).slider_sources
    assert manifest["QIDold"]["replacement_qid"] is None
    manifest["QIDold"]["replacement_qid"] = "QIDtrips"
    return manifest


def test_binding_does_not_mutate_survey_or_assume_a_replacement(tmp_path):
    data = study()
    original = deepcopy(data)
    draft = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in draft.diagnostics)
    manifest = confirmed(data)
    entry = manifest["QIDold"]
    assert entry["branch_ids"] == ["FL_test"]
    assert [(p["qid"], p["language"]) for p in entry["prompts"]] == [("QIDother", ""), ("QIDother", "IT")]
    report = import_qsf(data, slider_sources=manifest)
    assert data == original and report.slider_sources == manifest
    assert "QIDold" in report.source.questions[1].raw_text
    survey = Survey.from_dict(report.survey.to_dict())
    rule, = survey.rule_collection.applicable_rules(1, before_rule=True)
    for value in (0, 1, 2, 3):
        assert bool(rule.evaluate({"trips.answer": value})) == (value < 2)
        assert survey["other"].render({"trips": {"answer": value}}).question_text == f"Amount: {value}"
    survey_path = tmp_path / "study.qsf"
    settings = tmp_path / "sources.json"
    survey_path.write_text(json.dumps(data))
    settings.write_text(json.dumps(manifest))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(survey_path), "--slider-sources", str(settings),
        "--output", str(tmp_path / "study.ep"),
    ])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["slider_sources"] == manifest


@pytest.mark.parametrize("change", ["version", "unconfirmed", "wrong_kind", "extra", "existing",
                                    "row", "translation", "unplaced", "inconsistent", "unknown"])
def test_invalid_slider_decisions_are_rejected(change):
    data = study()
    decision = confirmed(data)
    elements = data["SurveyElements"]
    if change == "version":
        elements[0]["Payload"]["QuestionText"] = "New edition"
    elif change == "unconfirmed":
        decision["QIDold"]["replacement_qid"] = None
    elif change == "wrong_kind":
        decision["QIDold"]["replacement_qid"] = "QIDother"
    elif change == "extra":
        elements[1]["Payload"]["Other"] = "q://QIDold/ChoiceNumericEntryValue/2"
        assert not import_qsf(data).slider_sources
    elif change == "existing":
        elements.append(dict(Element="SQ", PrimaryAttribute="QIDold",
                             Payload=dict(elements[0]["Payload"], QuestionID="QIDold")))
        assert not import_qsf(data).slider_sources
    elif change == "row":
        elements[0]["Payload"].update(ChoiceOrder=["4"], Choices={"4": {"Display": "New"}})
        decision = confirmed(data)
    elif change == "translation":
        decision["QIDold"]["prompts"].pop()
    elif change == "unplaced":
        elements[-1]["Payload"]["Flow"].pop(0)
        decision = confirmed(data)
    elif change == "inconsistent":
        elements[-1]["Payload"]["Flow"][-1]["BranchLogic"]["0"]["0"]["QuestionIDFromLocator"] = "QIDother"
        assert not import_qsf(data).slider_sources
    else:
        decision = {"QIDnew": decision["QIDold"]}
    with pytest.raises(ValueError, match="slider|replacement"):
        import_qsf(data, slider_sources=decision)


def threshold_gate():
    from tests.surveys.test_qsf_piped_writes import write
    from tests.surveys.test_qsf_rounded_thresholds import DRAW

    data = study()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    slider, comparison = flow
    comparison["BranchLogic"]["0"]["0"]["RightOperand"] = "${e://Field/price}"
    follow = comparison["Flow"]
    comparison["Flow"] = [write(3, enabled="1")]
    flag = dict(Type="Expression", LogicType="EmbeddedField", Operator="EqualTo",
                LeftOperand="enabled", RightOperand="1")
    gate = dict(Type="Branch", FlowID="FL_prompt", Flow=follow,
                BranchLogic={"Type": "BooleanExpression", "0": {"Type": "If", "0": flag}})
    flow[:] = [slider, write(1, enabled="0"), write(2, price=DRAW), comparison, gate]
    return data, flow


@pytest.mark.parametrize("op", ["GreaterThan", "GreaterThanOrEqual", "LessThan", "LessThanOrEqual"])
def test_missing_numeric_operand_cannot_enable_its_own_feedback(op):
    data, flow = threshold_gate()
    flow[3]["BranchLogic"]["0"]["0"]["Operator"] = op
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    assert not any(d.feature in ("BranchLogic", "PipedText") for d in report.diagnostics)
    proof, = report.inactive_branch_sources
    assert proof["reason"] == "missing_slider_threshold"
    assert proof["threshold"] == "price" and proof["flag"] == "enabled"
    assert proof["prompt_visits"] == [flow[-1]["Flow"][0]["FlowID"]]
    assert report.slider_sources["QIDold"]["replacement_qid"] is None
    survey = Survey.from_dict(report.survey.to_dict())
    assert "QIDold" in report.source.questions[1].raw_text
    assert "${" not in survey["other"].question_text
    write, = [a for a in report.assignments if a.get("kind") == "conditional_literal_write"]
    marker = write["condition_question"]
    skip, = survey.rule_collection.applicable_rules(survey.question_names.index(marker), before_rule=True)
    for price in [0, 1.5, 3]:
        assert skip.evaluate(dict(qsf_price=price, trips=3, QIDold=100))
    corrected = import_qsf(data, slider_sources=confirmed(data))
    assert not corrected.inactive_branch_sources
    assert "3" in corrected.survey["other"].render({"trips": {"answer": 3}}).question_text


@pytest.mark.parametrize("case", [
    "unguarded", "earlier", "other_gate", "or", "extra_write", "no_initial", "wrong_initial",
    "unknown_threshold", "equal", "hidden", "mismatch", "extension", "unclosed", "another_use",
])
def test_absent_slider_requires_complete_guard_and_write_proof(case):
    from tests.surveys.test_qsf_piped_writes import write

    data, flow = threshold_gate()
    gate = flow[-1]["BranchLogic"]["0"]
    test = flow[3]["BranchLogic"]["0"]["0"]
    if case == "unguarded":
        flow.append(dict(flow[-1]["Flow"][0], FlowID="FL_another"))
    elif case == "earlier":
        flow.insert(0, flow.pop())
    elif case == "other_gate":
        gate["0"]["RightOperand"] = "0"
    elif case == "or":
        gate["1"] = dict(gate["0"], RightOperand="0", Conjunction="Or")
    elif case == "extra_write":
        flow.insert(-1, write(5, enabled="1"))
    elif case == "no_initial":
        flow.pop(1)
    elif case == "wrong_initial":
        flow[1]["EmbeddedData"][0]["Value"] = "1"
    elif case == "unknown_threshold":
        test["RightOperand"] = "${e://Field/unknown}"
    elif case == "equal":
        test["Operator"] = "EqualTo"
    elif case == "hidden":
        test["_HiddenExpression"] = True
    elif case == "mismatch":
        test["QuestionIDFromLocator"] = "QIDtrips"
    elif case == "extension":
        test["NewOption"] = True
    elif case == "unclosed":
        flow.append(dict(Type="ReferenceSurvey", FlowID="FL_external"))
    else:
        data["SurveyElements"][0]["Payload"]["Other"] = test["LeftOperand"]
    report = import_qsf(data)
    assert not any(p.get("reason") == "missing_slider_threshold" for p in report.inactive_branch_sources)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
