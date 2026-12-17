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
