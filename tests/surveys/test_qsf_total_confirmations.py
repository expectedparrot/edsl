from copy import deepcopy
import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf, restore_total_confirmation
from tests.surveys.test_qsf_native_randomization import instrument


def study():
    source = instrument([["1", "4"], ["2", "3"]])
    first, slider, confirm = [source["SurveyElements"][i]["Payload"] for i in (0, 2, 3)]
    first.update(QuestionType="MC", Selector="SAVR", SubSelector="TX", Choices=[], ChoiceOrder=[])
    blocks, flow = source["SurveyElements"][-2:]
    blocks["Payload"][1]["Type"] = "Trash"
    flow["Payload"]["Flow"].pop()

    def term(qid, path, operator):
        locator = f"q://{qid}/{path}"
        return dict(Type="Expression", LogicType="Question", QuestionID=qid, QuestionIDFromLocator=qid,
                    Operator=operator, ChoiceLocator=locator, LeftOperand=locator)

    def logic(a, b):
        return {"0": {"Type": "If", "0": a, "1": dict(b, Conjuction="Or")}, "Type": "BooleanExpression"}

    equal = term("QID2", "ChoiceNumericEntryValue/7", "EqualTo")
    equal["RightOperand"] = "$e{ 80 - q://QID2/ChoiceNumericEntryValue/1 - q://QID1/ChoiceNumericEntryValue/9 }"
    yes = term("QID3", "SelectableChoice/2", "Selected")
    pipe = "${q://QID2/ChoiceNumericEntryValue/7}"
    slider.update(QuestionType="CS", Selector="HSLIDER", QuestionText="Costs " + pipe,
                  Choices={k: {"Display": k} for k in ["1", "7", "9"]}, ChoiceOrder=[7, 1, 9],
                  Configuration=dict(CSSliderMin=0, CSSliderMax=100, NumDecimals="0", GridLines=4, ShowValue=True))
    confirm.update(QuestionType="MC", Selector="SAVR", SubSelector="TX", QuestionText="Ok? " + pipe,
                   Configuration={}, Choices={"1": {"Display": "No"}, "2": {"Display": "Yes"}},
                   ChoiceOrder=[1, 2], InPageDisplayLogic={"Type": "BooleanExpression", "inPage": True,
                   "0": {"Type": "If", "0": dict(equal, Operator="NotEqualTo")}})
    for question, checks in [(slider, logic(equal, yes)), (confirm, logic(yes, equal))]:
        question["Validation"] = dict(Settings=dict(Type="CustomValidation", CustomValidation=dict(Logic=checks)))
    return source


def restore(template, row="9", prompt="Costs"):
    return restore_total_confirmation(
        template, replacement={"q://QID1/ChoiceNumericEntryValue/9": f"q://QID2/ChoiceNumericEntryValue/{row}"},
        slider_prompt=prompt, confirmation_prompt="Keep the amounts?",
    )


def test_only_restores_the_archived_pair_separately():
    data = study()
    original = deepcopy(data)
    result = import_qsf(data, include_archived_questions=True)
    assert data == original
    templates = result.archived_questions.total_confirmation_templates
    assert list(templates) == ["QID2"]
    assert all(not row["edsl_names"] for row in result.archived_questions.questions)
    assert result.survey.to_dict() == import_qsf(data).survey.to_dict()
    template = json.loads(json.dumps(templates["QID2"]))
    with pytest.raises(ValueError):
        restore(template, row="1")
    with pytest.raises(ValueError):
        restore(template, prompt="${unresolved}")
    package = restore(template)
    assert template == templates["QID2"]
    saved = Survey.from_dict(package.survey.to_dict())
    assert saved.question_names == ["amount_7", "amount_1", "amount_9", "confirm"]
    assert package.humanize_schema["questions"]["confirm"]["custom_validation"] == {"select_exact_answer": "Yes"}
    rule, = saved.rule_collection.applicable_rules(3, before_rule=True)
    for last in (0, 49, 50, 51):
        assert bool(rule.evaluate(dict(amount_7=0, amount_1=30, amount_9=last))) == (last == 50)


@pytest.mark.parametrize("change", ["live", "duplicate", "visibility", "validator", "order", "language",
                                   "labels", "other", "operator", "script", "logic"])
def test_do_not_guess_ambiguous_repairs(change):
    data = study()
    elements = data["SurveyElements"]
    first, slider, confirm = [elements[i]["Payload"] for i in (0, 2, 3)]
    blocks = elements[-2]["Payload"]
    if change == "live":
        blocks[-1]["Type"] = "Standard"
        elements[-1]["Payload"]["Flow"].append(dict(Type="Block", ID="BL_1", FlowID="FL_1"))
    elif change == "duplicate":
        blocks[1]["BlockElements"].append(blocks[1]["BlockElements"][0])
    elif change == "visibility":
        confirm["InPageDisplayLogic"]["0"]["0"]["Operator"] = "EqualTo"
    elif change == "validator":
        confirm["Validation"]["Settings"]["CustomValidation"]["Logic"]["0"]["1"]["RightOperand"] = "10"
    elif change == "order":
        blocks[-1]["BlockElements"].reverse()
    elif change == "language":
        slider["Language"] = {"ES": {"QuestionText": "Cantidad"}}
    elif change == "labels":
        slider["Labels"] = {"1": {"Display": "Unlikely"}}
    elif change == "other":
        first.update(Choices={"1": {"Display": "None"}}, ChoiceOrder=["1"])
    elif change == "operator":
        slider["Validation"]["Settings"]["CustomValidation"]["Logic"]["0"]["1"]["Conjuction"] = "And"
    elif change == "script":
        confirm["QuestionJS"] = "alter()"
    else:
        slider["Validation"]["Settings"]["CustomValidation"]["Logic"]["1"] = {"Type": "If"}
    assert not import_qsf(data, include_archived_questions=True).archived_questions.total_confirmation_templates


def test_cli_describes_repair_without_applying_it(tmp_path):
    from click.testing import CliRunner
    from edsl.__main__ import app

    path = tmp_path / "example.qsf"
    path.write_text(json.dumps(study()))
    response = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--include-archived-questions",
        "--output", str(tmp_path / "example.ep"),
    ])
    assert response.exit_code == 0, response.output[:300]
    inputs = json.loads(response.output)["data"]["total_confirmation_restoration"]["QID2"]
    assert inputs["invalid_locator"] == "q://QID1/ChoiceNumericEntryValue/9"
    assert inputs["replacement_candidate"] == "q://QID2/ChoiceNumericEntryValue/9"
    assert inputs["total"] == 80 and inputs["confirmation_id"] == "QID3"
