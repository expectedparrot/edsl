"""Exercise stable keys, displayed labels, and successive recipient field updates."""

from copy import deepcopy
import json

from click.testing import CliRunner
import pytest

from edsl import QuestionMultipleChoiceWithOther, Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from edsl.surveys.base import EndOfSurvey
from tests.surveys.test_qsf_choice_keys import keyed_survey
from tests.surveys.test_qsf_recipient_scenarios import source
from tests.surveys.test_qsf_text_piping import field_label_source


def keyed():
    data = keyed_survey()
    raw, more = data["SurveyElements"][:2]
    choices = raw["Payload"]["Choices"]
    choices["7"].update(TextEntry="true", TextEntryForceResponse=True)
    choices["2"].update(TextEntry="true")
    more["Payload"]["QuestionText"] = (
        "Label ${q://QIDpick/ChoiceGroup/SelectedChoices} "
        "detail ${q://QIDpick/ChoiceGroup/SelectedChoicesTextEntry}"
    )
    return data


def test_named_boxes_and_routing_keep_distinct_keys_when_labels_match():
    report = import_qsf(keyed())
    survey = Survey.from_dict(report.survey.to_dict())
    field = report.assignments[0]["fields"]["color"]
    context = {field: {"answer": "green"}}
    q = survey["pick"].render(context)
    assert q.option_labels == {"choice_7": "green", "choice_2": "green", "choice_9": "Neither"}
    assert q.write_in_options == {"choice_7": "required", "choice_2": "optional"}
    assert q.convert_to_regular_multiple_choice().option_labels == q.option_labels
    model = q.create_response_model()
    with pytest.raises(ValueError):
        model(answer="choice_7")
    assert model(answer="choice_2").answer == "choice_2"
    assert model(answer="choice_7: abc").answer == "choice_7: abc"
    assert survey.next_question("pick", {"pick": "choice_2"}).question_name == "more"
    assert survey.next_question("pick", {"pick": "choice_7: abc"}) == EndOfSurvey
    for key, expected in [
        ("choice_2", "Label green detail green"),
        ("choice_7: choice_7", "Label green detail choice_7"),
        ("choice_7: {{ city }}", "Label green detail {{ city }}"),
        ("choice_9", "Label Neither detail Neither"),
    ]:
        values = {**context, "pick": {"answer": key}, "city": "wrong"}
        assert survey["more"].render(values).question_text == expected


@pytest.mark.parametrize("labels", [{"a": "A"}, {"a": "A", "b": 4}, {"a": "A", "b": "B", "c": "C"}])
def test_invalid_keyed_labels_are_rejected(labels):
    with pytest.raises(ValueError):
        QuestionMultipleChoiceWithOther("q", "Which?", ["a", "b"],
                                        write_in_options={"b": "optional"}, option_labels=labels)


def guarded():
    data, field, test = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    branch = flow[2]
    branch["Flow"].insert(0, {
        "Type": "EmbeddedData", "FlowID": "FL_replace",
        "EmbeddedData": [{"Type": "Custom", "Field": "site", "Value": "new"}],
    })
    data["SurveyElements"][2]["Payload"]["QuestionText"] = "Result ${e://Field/site}"
    return data


def test_guarded_literal_preserves_incoming_value_and_latest_writer():
    data = guarded()
    branch = deepcopy(data["SurveyElements"][-1]["Payload"]["Flow"][2])
    branch.update(FlowID="FL_next", Flow=branch["Flow"][:1])
    branch["Flow"][0].update(FlowID="FL_again", EmbeddedData=[dict(Type="Custom", Field="site", Value="last")])
    branch["BranchLogic"]["0"]["0"].update(Operator="EqualTo", RightOperand="new")
    data["SurveyElements"][-1]["Payload"]["Flow"].insert(-1, branch)
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    initial, first, second = [p for p in report.assignments if "site" in p.get("fields", {})]
    for incoming in ("001", "{{ untouched }}", "excluded"):
        ctx = {"scenario": {"site": incoming}, "untouched": "oops"}
        name = initial["fields"]["site"]
        ctx[name] = survey[name].answer_question_directly(ctx)
        for plan, expected in ((first, "new"), (second, "last")):
            marker = plan["condition_question"]
            rule, = [r for r in survey.rule_collection if r.before_rule and r.current_q == survey.question_names.index(marker)]
            assert bool(rule.evaluate({name: ctx[name]["answer"]})) == (incoming == "excluded")
            if incoming != "excluded":
                ctx[marker] = {"answer": "taken"}
            name = plan["fields"]["site"]
            ctx[name] = survey[name].answer_question_directly(ctx)
            assert ctx[name]["answer"] == ("excluded" if incoming == "excluded" else expected)
        assert survey["end"].render(ctx).question_text == "Result " + ctx[name]["answer"]


def test_incoming_text_can_be_replaced_by_a_required_entry():
    data = guarded()
    elements = data["SurveyElements"]
    elements[0]["PrimaryAttribute"] = elements[0]["Payload"]["QuestionID"] = "QID1"
    elements[-2]["Payload"][0]["BlockElements"][0]["QuestionID"] = "QID1"
    elements[0]["Payload"]["Validation"] = {"Settings": {"ForceResponse": "ON", "Type": "None"}}
    write = elements[-1]["Payload"]["Flow"][2]["Flow"][0]
    write["EmbeddedData"][0]["Value"] = "${q://QID1/ChoiceTextEntryValue}"
    report = import_qsf(data)
    plan, = [p for p in report.assignments if p.get("kind") == "conditional_piped_write"]
    assert plan["answer_inputs"] == {"QID1": "entry"}
    field = plan["fields"]["site"]
    initial = report.assignments[0]["fields"]["site"]
    for taken, expected in ((True, "{{ literal }}"), (False, "001")):
        ctx = {initial: {"answer": "001"}, "entry": {"answer": "{{ literal }}"}, "literal": "oops"}
        if taken:
            ctx[plan["condition_question"]] = {"answer": "taken"}
        assert report.survey[field].answer_question_directly(ctx)["answer"] == expected
    elements[0]["Payload"].pop("Validation")
    assert not any(p.get("kind") == "conditional_piped_write" for p in import_qsf(data).assignments)


def test_incoming_row_labels_keep_duplicate_ratings_separate():
    data = field_label_source("Matrix")
    data["SurveyElements"][-1]["Payload"]["Flow"][0] = {
        "Type": "EmbeddedData", "FlowID": "FL_input",
        "EmbeddedData": [dict(Field="color", Type="Recipient")],
    }
    data["SurveyElements"][0]["Payload"]["QuestionText"] = "Rate ${e://Field/color}"
    report = import_qsf(data)
    name = report.assignments[0]["fields"]["color"]
    q = Survey.from_dict(report.survey.to_dict())["pick"].render({name: {"answer": "green"}})
    assert q.item_labels == {"row_7": "green", "row_2": "green"}
    answers = {"row_7": "Low", "row_2": "High"}
    assert q.create_response_model()(answer=answers).model_dump()["answer"] == answers


def test_cli_reports_keyed_modes_and_replacements(tmp_path):
    for i, data in enumerate([keyed(), guarded()]):
        path = tmp_path / f"study{i}.qsf"
        path.write_text(json.dumps(data))
        result = CliRunner().invoke(app, ["surveys", "import-qsf", str(path), "--output", str(path.with_suffix(".ep"))])
        assert result.exit_code == 0, result.output
        summary = json.loads(result.output)["data"]
        if i:
            row, = summary["replaced_recipient_inputs"]
            assert row["field"] == "site" and row["initial"] != row["replacement"]
        else:
            assert summary["keyed_write_ins"]["pick"] == {"choice_7": "required", "choice_2": "optional"}
