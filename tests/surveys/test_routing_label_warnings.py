import json

import pytest
from click.testing import CliRunner

from edsl import Jobs, QuestionCheckBox, QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.__main__ import app
from edsl.cli_commands.routing_labels import routing_label_warnings


def survey_with_rules():
    mode = QuestionMultipleChoice(question_name="mode", question_text="How?", question_options=["At a desk", "Online"])
    support = QuestionCheckBox(question_name="support", question_text="What support?", question_options=["Translation", "Childcare"])
    comments = QuestionFreeText(question_name="notes", question_text="How did you hear about us?")
    follow = QuestionFreeText(question_name="follow", question_text="What did you think of the Walk-in program?")
    survey = Survey([mode, support, comments, follow])
    for expression in (
        "'Walk-in' == {{ mode.answer }}",
        "{{ mode.answer }} in ['Online', 'Post']",
        "'Interpreter' not in {{ support.answer }}",
        "{{ notes.answer }} == 'Post'",
        "'line' in {{ mode.answer }}",
    ):
        survey.add_skip_rule("follow", expression)
    return survey


@pytest.mark.parametrize("source", ["survey", "job", "summary"])
def test_cli_surfaces_stale_routing_labels_without_changing_the_saved_object(tmp_path, source):
    survey = survey_with_rules()
    path = tmp_path / "object.ep"
    obj = Jobs(survey=survey) if source == "job" else survey
    obj.git.save(path, sync_coop=False)
    original = path.read_bytes()
    args = ["surveys", "show", str(path)] if source == "summary" else ["validate", "--file", str(path)]
    reply = CliRunner().invoke(app, args)
    assert reply.exit_code == 0, reply.output
    body = json.loads(reply.output)
    warnings = body["warnings"]
    assert body["status"] == "ok"
    assert {(w["answer_question"], w["label"]) for w in warnings} == {("mode", "Walk-in"), ("mode", "Post"), ("support", "Interpreter")}
    for warning in warnings:
        assert warning["code"] == "UNKNOWN_ROUTING_LABEL"
        assert warning["rule_question"] == "follow" and warning["phase"] == "before"
        assert warning["label"] in warning["expression"]
        assert warning["choices"] == survey[warning["answer_question"]].question_options
    assert path.read_bytes() == original


@pytest.mark.parametrize("options,permissive", [(["{{ product }}", "None"], False), (["Desk", "Online"], True)])
def test_skips_choices_that_may_change_or_allow_other_answers(options, permissive):
    q = QuestionMultipleChoice(question_name="mode", question_text="How?", question_options=options, permissive=permissive)
    f = QuestionFreeText(question_name="note", question_text="Why?")
    s = Survey([q, f])
    s.add_rule("mode", "{{ mode.answer }} == 'Elsewhere'", "note")
    assert routing_label_warnings(s) == []


def test_skips_computed_answers_and_dynamic_comparands():
    survey = survey_with_rules()
    existing = routing_label_warnings(survey)
    for expression in ("{{ mode.answer }}.lower() == 'online'", "{{ mode.answer }} == '{{ scenario.expected }}'"):
        survey.add_skip_rule("follow", expression)
    assert routing_label_warnings(survey) == existing
