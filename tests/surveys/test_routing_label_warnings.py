import json

import pytest
from click.testing import CliRunner

from edsl import Jobs, QuestionCheckBox, QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.__main__ import app
from edsl.cli_commands.routing_labels import review_routing_labels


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
    assert review_routing_labels(s)[1] == []


def test_skips_computed_answers_and_dynamic_comparands():
    survey = survey_with_rules()
    existing = review_routing_labels(survey)[1]
    for expression in ("{{ mode.answer }}.lower() == 'online'", "{{ mode.answer }} == '{{ scenario.expected }}'"):
        survey.add_skip_rule("follow", expression)
    assert review_routing_labels(survey)[1] == existing


def test_locates_after_rule_and_caps_the_choices_returned_per_warning():
    options = [f"Branch {i}" for i in range(25)]
    branch = QuestionMultipleChoice(question_name="branch", question_text="Which branch?", question_options=options)
    note = QuestionFreeText(question_name="note", question_text="Why?")
    survey = Survey([branch, note])
    survey.add_stop_rule("branch", "branch == 'Old site' or branch in ('Old site', 'Branch 24')")
    warning, = review_routing_labels(survey)[1]
    assert (warning["rule_question"], warning["phase"], warning["label"]) == ("branch", "after", "Old site")
    assert warning["choices"] == options[:20] and warning["choice_count"] == 25


def test_repaired_branch_and_real_free_text_match_are_valid():
    from edsl import QuestionYesNo

    callback = QuestionYesNo(question_name="callback", question_text="Call you?")
    referral = QuestionFreeText(question_name="referral", question_text="Who referred you?")
    when = QuestionFreeText(question_name="when", question_text="When?")
    survey = Survey([callback, referral, when])
    survey.add_skip_rule("when", "{{ callback.answer }} == 'No' or {{ referral.answer }} == 'Partner'")
    assert review_routing_labels(survey)[1] == []


def test_warning_report_roundtrips_and_is_replaced_on_a_clean_validation(tmp_path):
    import csv

    path, report = tmp_path / "study.ep", tmp_path / "checks" / "warnings.csv"
    survey_with_rules().git.save(path, sync_coop=False)
    args = ["validate", "--file", str(path), "--warnings-csv", str(report)]
    response = CliRunner().invoke(app, args)
    assert response.exit_code == 0, response.output
    body = json.loads(response.output)
    assert body["data"]["warnings_report"] == {"path": str(report), "count": 3}
    with report.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert [row["label"] for row in rows] == [w["label"] for w in body["warnings"]]
    assert json.loads(rows[0]["choices"]) == ["At a desk", "Online"]
    Survey.example().git.save(path, sync_coop=False)
    assert CliRunner().invoke(app, args).exit_code == 0
    assert report.read_text().splitlines() == ["code,message"]


def test_invalid_inputs_and_collisions_preserve_existing_files(tmp_path):
    source = tmp_path / "source.json"
    source.write_text('{"invalid":true}')
    report = tmp_path / "review.csv"
    report.write_text("previous")
    args = ["validate", "--file", str(source), "--warnings-csv"]
    assert CliRunner().invoke(app, args + [str(report)]).exit_code != 0
    assert report.read_text() == "previous"
    original = json.dumps(survey_with_rules().to_dict())
    source.write_text(original)
    assert CliRunner().invoke(app, args + [str(source)]).exit_code == 2
    assert source.read_text() == original


@pytest.mark.parametrize("kind,spec,fragment", [
    ("question", {"type": "free_text", "question_text": "Explain."}, "question_name was omitted"),
    ("prompt", {"text": "{{ missing"}, "not a valid Jinja template"),
])
def test_csv_preserves_preexisting_validation_warnings(tmp_path, kind, spec, fragment):
    import csv

    report = tmp_path / "warnings.csv"
    result = CliRunner().invoke(app, ["validate", "--type", kind, "--json", json.dumps(spec), "--warnings-csv", str(report)])
    assert result.exit_code == 0, result.output
    with report.open(newline="", encoding="utf-8") as stream:
        row, = csv.DictReader(stream)
    assert fragment in row["message"]
    assert json.loads(result.output)["data"]["warnings_report"]["count"] == 1


def test_warning_columns_select_and_order_fields_and_protect_existing_report(tmp_path):
    import csv

    source, target = tmp_path / "survey.ep", tmp_path / "review.csv"
    survey_with_rules().git.save(source, sync_coop=False)
    args = ["validate", "--file", str(source), "--warnings-csv", str(target)]
    selected = ["--warning-column", "label", "--warning-column", "rule_question"]
    result = CliRunner().invoke(app, args + selected)
    assert result.exit_code == 0, result.output
    with target.open(newline="") as stream:
        reader = csv.DictReader(stream)
        assert reader.fieldnames == ["label", "rule_question"]
        assert {r["label"] for r in reader} == {"Walk-in", "Post", "Interpreter"}
    previous = target.read_bytes()
    bad = CliRunner().invoke(app, args + ["--warning-column", "question_location"])
    assert bad.exit_code == 2 and "rule_question" in json.loads(bad.output)["error"]["suggestion"]
    assert target.read_bytes() == previous
    assert CliRunner().invoke(app, args[:3] + selected).exit_code == 2
    Survey.example().git.save(source, sync_coop=False)
    assert CliRunner().invoke(app, args + selected).exit_code == 0
    assert target.read_text().splitlines() == ["label,rule_question"]


def test_clean_review_explains_why_a_retired_label_can_still_be_typed():
    survey = Survey([
        QuestionMultipleChoice(question_name="ticket", question_text="Ticket?", question_options=["Pass", "Workshop"]),
        QuestionFreeText(question_name="referral", question_text="Who referred you?"),
        QuestionFreeText(question_name="follow", question_text="Tell us more."),
    ])
    survey.add_skip_rule("follow", "{{ referral.answer }} != 'Studio tour' or {{ ticket.answer }} == 'Pass'")
    result = CliRunner().invoke(app, ["validate", "--json", json.dumps(survey.to_dict())])
    assert result.exit_code == 0, result.output
    body = json.loads(result.output)
    assert body["warnings"] == []
    check = body["data"]["routing_label_check"]
    assert check["fixed_choice_labels_checked"] == 1
    assert check["unknown_fixed_choice_labels"] == check["rules_without_a_fixed_choice_check"] == 0
    assert check["free_text_comparison_count"] == 1
    assert check["free_text_comparisons"] == [{"rule_question": "follow", "answer_question": "referral", "literal": "Studio tour"}]


def test_scope_limits_free_text_preview_and_counts_all_literals():
    survey = Survey([
        QuestionFreeText(question_name="referral", question_text="Who referred you?"),
        QuestionFreeText(question_name="follow", question_text="Tell us more."),
    ])
    partners = [f"Partner {n}" for n in range(12)]
    survey.add_skip_rule("follow", f"referral in {partners!r}")
    check, warnings = review_routing_labels(survey)
    assert warnings == []
    assert check["fixed_choice_labels_checked"] == 0
    assert check["rules_without_a_fixed_choice_check"] == 1
    assert check["free_text_comparison_count"] == 12
    assert [row["literal"] for row in check["free_text_comparisons"]] == partners[:10]


def test_show_links_to_a_working_report_for_a_clean_survey(tmp_path, monkeypatch):
    import shlex

    monkeypatch.chdir(tmp_path)
    source = "reviewer's form.ep"
    survey = Survey([
        QuestionFreeText(question_name="source", question_text="Who referred you?"),
        QuestionFreeText(question_name="detail", question_text="Tell us more."),
    ])
    survey.add_skip_rule("detail", "source != 'Program'")
    survey.git.save(source, sync_coop=False)
    runner = CliRunner()
    show = runner.invoke(app, ["surveys", "show", source])
    assert show.exit_code == 0, show.output
    example = json.loads(show.output)["data"]["routing_label_check"]["export_example"]
    binary, *args = shlex.split(example)
    assert binary == "ep"
    export = runner.invoke(app, args)
    assert export.exit_code == 0, export.output
    assert (tmp_path / "review.csv").read_text().splitlines() == ["rule_question,label"]


@pytest.mark.parametrize("columns", [[], ["--warning-column", "label"]])
def test_warning_report_displays_formula_labels_as_text(tmp_path, columns):
    import csv

    survey = survey_with_rules()
    survey.add_skip_rule("follow", "{{ mode.answer }} == '=1+1'")
    source, report = tmp_path / "survey.ep", tmp_path / "warnings.csv"
    survey.git.save(source, sync_coop=False)
    result = CliRunner().invoke(app, ["validate", "--file", str(source), "--warnings-csv", str(report), *columns])
    assert result.exit_code == 0, result.output
    assert "=1+1" in {w["label"] for w in json.loads(result.output)["warnings"]}
    with report.open(newline="") as stream:
        assert "'=1+1" in {row["label"] for row in csv.DictReader(stream)}
