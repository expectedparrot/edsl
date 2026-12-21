"""A submitted field has one identity even when the labels repeat."""
import json

import pytest
from click.testing import CliRunner

from edsl import Survey, Model, Scenario
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_entered_form_rows import roster


def choices(selector="MAVR", *, all_fields=False, fixed=False):
    data = roster()
    form, target = [e["Payload"] for e in data["SurveyElements"][:2]]
    form["Validation"] = {"Settings": {"ForceResponse": "OFF"}}
    target.pop("Answers", None)
    target.pop("AnswerOrder", None)
    target.update(
        QuestionType="RO" if selector == "DND" else "MC", Selector=selector, SubSelector="TX",
        Validation={"Settings": {"Type": "None", "ForceResponse": "OFF"}},
        QuestionText="Choose entries.",
    )
    if all_fields:
        target["DynamicChoices"]["Locator"] = "q://QIDnames/ChoiceGroup/AllChoicesTextEntry"
    if fixed:
        target.update(Choices={"3": {"Display": "Original"}}, ChoiceOrder=[3])
    return data


@pytest.mark.parametrize("selector", ["MAVR", "SAVR", "DND"])
@pytest.mark.parametrize("all_fields", [False, True])
def test_form_choice_labels_are_per_response(selector, all_fields):
    report = import_qsf(choices(selector, all_fields=all_fields))
    survey = Survey.from_dict(report.survey.to_dict())
    first, second, third, follow = survey.question_names
    binding = report.questions[-1]["form_choices"]
    assert report.humanize_schema["questions"][follow]["optional"]
    assert binding["fields"] == {"3": first, "1": second, "8": third}
    assert binding["entered_only"] is not all_fields
    if not all_fields:
        skip, = survey.rule_collection.applicable_rules(3, before_rule=True)
        assert skip.evaluate({}) and skip.evaluate({first: "", second: None})
        assert not skip.evaluate({first: "None"})
    literal = "{{ shop }} <b>hello</b>"
    answers = {first: {"answer": literal}, third: {"answer": literal}, "shop": "Pine"}
    item = survey[follow].render(answers)
    keys = ["field_3", "field_1", "field_8"] if all_fields else ["field_3", "field_8"]
    assert item.question_options == keys
    assert item.option_labels == {key: "" if key == "field_1" else literal for key in keys}
    answers[second] = {"answer": "0"}
    assert survey[follow].render(answers).option_labels["field_1"] == "0"
    if selector == "MAVR":
        assert report.checkboxes[follow].encode(["field_8"])["selected"] == ["x8"]


def test_rank_with_added_choice_keeps_distinct_columns():
    report = import_qsf(choices("DND", fixed=True))
    survey = Survey.from_dict(report.survey.to_dict())
    first, _, _, name = survey.question_names
    assert survey[name].render({}).question_options == ["choice_3"]
    item = survey[name].render({first: {"answer": "Original"}})
    assert item.num_selections == 2
    assert item.option_labels == dict.fromkeys(["choice_3", "field_3"], "Original")
    assert report.rankings[name].encode(["field_3", "choice_3"]) == {
        "3": "2", "x3": "1", "x1": "", "x8": "",
    }


@pytest.mark.parametrize("case", ["unsubmitted", "recode", "missing", "bad_order", "mixed"])
def test_unresolved_form_binding_is_not_guessed(case):
    data = choices()
    form, target, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    if case == "unsubmitted":
        blocks[0]["BlockElements"].pop(1)
    elif case == "recode":
        target["RecodeValues"] = {"x1": "9"}
    elif case == "missing":
        target["DynamicChoices"]["Locator"] = "q://absent/ChoiceGroup/EnteredChoicesTextEntry"
    elif case == "bad_order":
        form["ChoiceOrder"] = ["3", "3", "1"]
    else:
        target.update(Choices={"3": {"Display": "Other", "TextEntry": "on"}}, ChoiceOrder=[3])
    assert not import_qsf(data).questions[-1].get("form_choices")


@pytest.mark.parametrize("selector", ["MAVR", "SAVR", "DND"])
def test_model_gets_literal_labels_and_returns_keys(selector):
    survey = import_qsf(choices(selector)).survey
    survey.questions[-1].question_text = "Choose entries. At {{ shop }}."
    literal = "{{ shop }} identical"
    expected = {"SAVR": "field_8", "MAVR": ["field_8"], "DND": ["field_8", "field_3", "field_1"]}[selector]

    def respond(user_prompt, system_prompt, files_list):
        return json.dumps(expected) if "Choose entries." in user_prompt else literal

    result = survey.by(Scenario({"shop": "Pine"})).by(Model("test", func=respond)).run(
        disable_remote_inference=True, disable_remote_cache=True, cache=False, stop_on_exception=True
    )
    name = survey.question_names[-1]
    prompt = str(result.select(f"prompt.{name}_user_prompt").to_list()[0])
    assert "field_8: " + literal in prompt
    assert result[0].answer[name] == expected


def test_cli_shows_field_keys(tmp_path):
    source = tmp_path / "fields.qsf"
    source.write_text(json.dumps(choices()))
    run = CliRunner().invoke(app, ["surveys", "import-qsf", str(source), "--output", str(tmp_path / "fields.ep")])
    assert run.exit_code == 0, run.output
    row, = json.loads(run.output)["data"]["form_choices"]
    assert row["entered_only"] and set(row["fields"]) == {"1", "3", "8"}
