"""Editable text starts preserve form row IDs and reference only known sources."""

import json

from click.testing import CliRunner
import pytest

from edsl import QuestionNumerical, Survey
from edsl.__main__ import app
from edsl.coop.coop_humanize_schema import validate_humanize_schema, HumanizeSchemaValidationError
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_text_piping import source, PIPE


def start(text):
    return {"TEXT": {"Text": text}}


def study():
    data, block, follow = source()
    follow.update(
        QuestionText="Check the entries", Selector="FORM",
        Choices={"2": {"Display": "Language"}, "7": {"Display": "Code"}},
        ChoiceOrder=["7", "2"], DefaultChoices={"2": start("English"), "7": start(PIPE)},
    )
    return data, block, follow


def test_reordered_form_uses_ids_and_keeps_both_starts(tmp_path):
    data, _, _ = study()
    result = import_qsf(data)
    survey = Survey.from_dict(result.survey.to_dict())
    validate_humanize_schema(survey, result.humanize_schema)
    prior, code, language = survey.question_names
    assert survey[code].question_text.endswith("Code")
    assert survey[language].question_text.endswith("Language")
    assert result.preselected_choices == {
        code: {"initial_text": {"source": "answer", "value": prior}},
        language: {"initial_text": {"source": "literal", "value": "English"}},
    }
    path = tmp_path / "starts.qsf"
    path.write_text(json.dumps(data))
    cli = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--output", str(tmp_path / "starts.ep")
    ])
    assert cli.exit_code == 0, cli.output
    assert json.loads(cli.output)["data"]["text_prefills"] == {
        name: settings["initial_text"] for name, settings in result.preselected_choices.items()
    }


@pytest.mark.parametrize("mode", ["same page", "later", "stale", "partial", "unknown", "extra"])
def test_ambiguous_forms_keep_the_entire_review(mode):
    data, block, follow = study()
    if mode == "same page":
        block["BlockElements"].pop(1)
    if mode == "later":
        block["BlockElements"].reverse()
    if mode == "stale":
        follow["DefaultChoices"]["9"] = start("Stale")
    if mode == "partial":
        follow["DefaultChoices"]["7"] = start("Code " + PIPE)
    if mode == "unknown":
        follow["DefaultChoices"]["7"] = start(PIPE.replace("QID1", "QID999"))
    if mode == "extra":
        follow["DefaultChoices"]["2"]["Other"] = True
    result = import_qsf(data)
    assert not result.preselected_choices
    assert any(d.feature == "DefaultChoices" for d in result.diagnostics)


@pytest.mark.parametrize("mode", ["recipient", "undeclared", "duplicate", "system", "computed"])
def test_scenario_defaults_require_an_unambiguous_input(mode):
    data, _, follow = source()
    follow["QuestionText"] = "Check your code"
    key = "ResponseID" if mode == "system" else "participant_id"
    follow["DefaultChoices"] = start("${e://Field/" + key + "}")
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if mode != "undeclared":
        entry = {"Field": key, "Type": "Recipient"}
        if mode == "computed":
            entry.update(Type="Custom", Value="$e{ unsupported }")
        flow.insert(0, {"Type": "EmbeddedData", "FlowID": "input",
                        "EmbeddedData": [entry] * (2 if mode == "duplicate" else 1)})
    result = import_qsf(data)
    if mode in ("recipient", "undeclared"):
        assert result.preselected_choices["feedback"]["initial_text"] == {
            "value": key, "source": "scenario"
        }
    else:
        assert not result.preselected_choices


@pytest.mark.parametrize("value", ["1e2", "NaN", "1.2.3", "2 days"])
def test_numeric_start_is_a_decimal_string(value):
    survey = Survey([QuestionNumerical(question_name="amount", question_text="How much?")])
    entry = {"source": "literal", "value": "-2.50"}
    schema = {"questions": {"amount": {"initial_text": entry}}}
    validate_humanize_schema(survey, schema)
    entry["value"] = value
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(survey, schema)


def test_generated_integer_start_survives_omitted_auto_result_type():
    from edsl import QuestionCompute, QuestionFreeText

    survey = Survey([
        QuestionCompute(question_name="code", question_text="12345"),
        QuestionFreeText(question_name="confirm", question_text="Check your code"),
    ])
    survey = Survey.from_dict(survey.to_dict())
    assert "result_type" not in survey["code"].to_dict()
    validate_humanize_schema(survey, {
        "questions": {"confirm": {"initial_text": {"source": "answer", "value": "code"}}}
    })
