"""Form fields become rows only after their source page is submitted."""

import json

import pytest
from click.testing import CliRunner

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_conditional_rows import entry, form
from tests.surveys.test_qsf_matrix_carry import grids


def roster():
    data = form()
    names, target, blocks, flow = (e["Payload"] for e in data["SurveyElements"])
    blocks[0]["BlockElements"].extend([{"Type": "Page Break"}, *blocks.pop()["BlockElements"]])
    flow["Flow"].pop()
    names.update(
        ChoiceOrder=["3", "1", "8"],
        Validation={"Settings": {
            "Type": "CustomValidation", "ForceResponse": "OFF", "ForceResponseType": "RequestResponse",
            "CustomValidation": {"Logic": {"Type": "BooleanExpression", "0": {
                "Type": "If", "0": entry("3"), "1": {**entry("8"), "Conjuction": "And"},
            }}},
        }},
    )
    names["Choices"]["8"] = {"Display": "Third"}
    for key in ("Choices", "ChoiceOrder", "Randomization"):
        target.pop(key)
    target["DynamicChoices"] = {
        "Type": "Dynamic", "DynamicType": "ChoiceGroup",
        "Locator": "q://QIDnames/ChoiceGroup/EnteredChoicesTextEntry",
    }
    return data


@pytest.mark.parametrize("selector", ["DL", "SingleAnswer"])
def test_entered_form_rows_recompute_after_edits(selector):
    data = roster()
    data["SurveyElements"][1]["Payload"]["SubSelector"] = selector
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    first, second, third, matrix = survey.question_names
    fields = {"3": first, "1": second, "8": third}
    assert report.questions[0]["required_form_fields"] == {"3": first, "8": third}
    assert report.questions[1]["entered_form_rows"] == {"source_id": "QIDnames", "fields": fields}
    schema = report.humanize_schema["questions"]
    assert [schema.get(n, {}).get("optional", False) for n in fields.values()] == [False, True, False]
    rule, = survey.rule_collection.applicable_rules(3, before_rule=True)
    assert rule.evaluate({}) and rule.evaluate({first: "", second: None})
    for text in ["None", "0", "O'Brien", "{{ literal }}"]:
        assert not rule.evaluate({first: text})
        answers = {first: {"answer": text}, second: {"answer": ""}, third: {"answer": text}}
        grid = survey[matrix].render(answers)
        assert grid.question_items == ["row_3", "row_8"]
        assert grid.item_labels == {"row_3": text, "row_8": text}
        answers[second]["answer"] = "added"
        assert survey[matrix].render(answers).question_items == ["row_3", "row_1", "row_8"]


@pytest.mark.parametrize("case", ["or", "locator", "mixed"])
def test_partial_validation_is_never_applied(case):
    data = roster()
    check = data["SurveyElements"][0]["Payload"]["Validation"]["Settings"]["CustomValidation"]["Logic"]["0"]["1"]
    if case == "or":
        check["Conjuction"] = "Or"
    elif case == "locator":
        check["LeftOperand"] = entry("3")["LeftOperand"]
    else:
        check["Operator"] = "Empty"
    report = import_qsf(data)
    assert "required_form_fields" not in report.questions[0]
    assert any(d.feature == "Validation" and d.source_id == "QIDnames" for d in report.diagnostics)


@pytest.mark.parametrize("case", ["other", "mixed", "random", "incomplete"])
def test_ambiguous_rows_stay_in_review(case):
    data = roster()
    source, target = (e["Payload"] for e in data["SurveyElements"][:2])
    if case == "other":
        target["DynamicChoices"]["Locator"] = "q://QIDunknown/ChoiceGroup/EnteredChoicesTextEntry"
    elif case == "mixed":
        target["Choices"] = {"5": {"Display": "Other"}}
    elif case == "random":
        target["Randomization"] = {"Type": "All"}
    else:
        source["ChoiceOrder"].pop()
    report = import_qsf(data)
    assert not any(r.get("entered_form_rows") for r in report.questions)
    assert any(d.feature == "DynamicChoices" for d in report.diagnostics)


@pytest.mark.parametrize("form_source", [True, False])
def test_archived_grid_is_separate(form_source):
    data = roster() if form_source else grids("Unselected")
    blocks = data["SurveyElements"][-2]["Payload"]
    deleted = blocks[0]["BlockElements"].pop()
    blocks.append({"ID": "BL_trash", "Type": "Trash", "BlockElements": [deleted]})
    report = import_qsf(data, include_archived_questions=True)
    assert all(r["qid"] != "QIDrate" for r in report.questions)
    pair = report.archived_questions.carry_forward_blocks["QIDrate"]
    assert pair.questions[-1]["entered_form_rows" if form_source else "carried_matrix_rows"]
    assert pair.survey.question_names[-1] not in report.survey.question_names


def test_cli_reports_stable_fields(tmp_path):
    source = tmp_path / "roster.qsf"
    source.write_text(json.dumps(roster()))
    run = CliRunner().invoke(app, ["surveys", "import-qsf", str(source), "--output", str(tmp_path / "roster.ep")])
    assert run.exit_code == 0, run.output
    data = json.loads(run.output)["data"]
    assert set(data["entered_form_rows"][0]["fields"]) == {"3", "1", "8"}
    assert set(data["required_form_fields"][0]["fields"]) == {"3", "8"}
