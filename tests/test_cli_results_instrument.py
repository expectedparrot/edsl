"""Verify saved instruments independently of matching response counts and column names."""

import json

from click.testing import CliRunner

from edsl import Model, QuestionFreeText, Results, Survey
from edsl.__main__ import app


def test_check_recorded_survey_and_inspect_each_source(tmp_path):
    expected = Survey(
        [QuestionFreeText(question_name="feedback", question_text="Rate reliability.")]
    )
    recorded = Survey(
        [QuestionFreeText(question_name="feedback", question_text="Rate fares.")]
    )
    results_file, job_file = tmp_path / "answers.ep", tmp_path / "job.ep"
    Results(survey=recorded, data=[]).git.save(results_file, sync_coop=False)
    expected.by(Model("test")).git.save(job_file, sync_coop=False)
    runner = CliRunner()
    check = ["results", "check-survey", str(results_file), "--against", str(job_file)]
    mismatch = runner.invoke(app, check)
    assert mismatch.exit_code == 5, mismatch.output
    err = json.loads(mismatch.output)["error"]
    assert err["code"] == "SURVEY_MISMATCH"
    assert err["details"][0]["results_path"] == str(results_file)
    assert err["details"][0]["survey_matches"] is False
    assert err["details"][0]["changed_questions"] == [
        {
            "question": "feedback",
            "differences": {
                "question_text": {
                    "expected": "Rate reliability.",
                    "recorded": "Rate fares.",
                }
            },
        }
    ]
    for path, kind, wording in [
        (job_file, "Jobs", "Rate reliability."),
        (results_file, "Results", "Rate fares."),
    ]:
        result = runner.invoke(app, ["surveys", "questions", str(path)])
        assert result.exit_code == 0, result.output
        info = json.loads(result.output)["data"]
        assert info["source_object_type"] == kind
        assert info["questions"][0]["question_text"] == wording
        shown = runner.invoke(app, ["surveys", "show", str(path)])
        assert shown.exit_code == 0, shown.output
        summary = json.loads(shown.stdout)["data"]
        assert summary["source_object_type"] == kind
        assert summary["questions"][0]["question_text"] == wording
        markdown = runner.invoke(app, ["surveys", "show", str(path), "--markdown", "--with-question-names"])
        assert markdown.exit_code == 0 and wording in markdown.stdout and "[feedback]" in markdown.stdout
        inspected = runner.invoke(app, ["inspect", str(path)])
        assert (
            json.loads(inspected.output)["data"]["stored_survey"]["sample_questions"][
                0
            ]["question_text"]
            == wording
        )
        assert (
            wording in runner.invoke(app, ["inspect", str(path), "--markdown"]).output
        )
    expected_file = tmp_path / "recorded.json"
    expected_file.write_text(json.dumps(recorded.to_dict()))
    same = runner.invoke(app, [*check[:-1], str(expected_file)])
    assert same.exit_code == 0, same.output
    assert json.loads(same.output)["data"]["survey_matches"]


def test_routing_differences_survive_question_match():
    from edsl.cli_commands.results import _survey_differences

    original = Survey.example()
    changed = Survey.from_dict(original.to_dict())
    changed.add_stop_rule("q0", "{{ q0.answer }} == 'no'")
    delta = _survey_differences(original, changed)
    assert delta["different_survey_fields"] == ["rule_collection"]
    assert delta["changed_questions"] == []


def test_pydantic_required_property_order_across_package_formats(tmp_path):
    from edsl.questions.question_pydantic import QuestionPydantic

    survey = Survey([QuestionPydantic.example()])
    job_path, results_path = tmp_path / "job.ep", tmp_path / "results.ep"
    survey.by(Model("test")).git.save(job_path, sync_coop=False)
    Results(survey=survey, data=[]).git.save(results_path, sync_coop=False)
    check = CliRunner().invoke(
        app, ["results", "check-survey", str(results_path), "--against", str(job_path)]
    )
    assert check.exit_code == 0, check.output

def test_embedded_show_routing_paging_and_edit_boundary(tmp_path):
    from edsl import AgentList, QuestionMultipleChoice

    survey = Survey([
        QuestionMultipleChoice(question_name="ask", question_text="Continue?", question_options=["Yes", "No"]),
        QuestionFreeText(question_name="explain", question_text="Tell us why."),
    ])
    survey.add_skip_rule("explain", "{{ ask.answer }} == 'No'")
    results = tmp_path / "field results.ep"
    Results(survey=survey, data=[]).git.save(results, sync_coop=False)
    original = results.read_bytes()
    runner = CliRunner()
    shown = runner.invoke(app, ["surveys", "show", str(results)])
    assert json.loads(shown.stdout)["data"]["rules"][0]["when_true"] == "Skip explain and end the survey"
    selected = runner.invoke(app, ["surveys", "show", str(results), "--markdown", "--page", "2", "--page-size", "1"])
    assert selected.exit_code == 0, selected.output
    assert "Tell us why." in selected.stdout and "Skip this question" in selected.stdout
    assert "Continue?" not in selected.stdout
    edit = runner.invoke(app, ["surveys", "drop-question", str(results), "--question", "ask"])
    assert edit.exit_code == 2 and json.loads(edit.stdout)["error"]["code"] == "UNSUPPORTED_OBJECT"
    assert results.read_bytes() == original
    panel = tmp_path / "my panel.ep"
    AgentList.example().git.save(panel, sync_coop=False)
    unsupported = runner.invoke(app, ["surveys", "show", str(panel)])
    message = json.loads(unsupported.stdout)["error"]
    assert message["code"] == "UNSUPPORTED_OBJECT" and "AgentList" in message["message"]
    assert f"ep inspect '{panel}'" in message["suggestion"]



def test_named_rule_effects_preserve_field_case():
    from edsl.cli_commands.surveys import _survey_summary

    survey = Survey([
        QuestionFreeText(question_name=name, question_text=name)
        for name in ["first", "middle", "lastItem"]
    ])
    survey.add_skip_rule("middle", "{{ first.answer }} == 'skip'")
    survey.add_rule("first", "{{ first.answer }} == 'jump'", "lastItem")
    survey.add_stop_rule("first", "{{ first.answer }} == 'stop'")
    rules = _survey_summary(survey)["rules"]
    skip, = [rule for rule in rules if rule["before_rule"]]
    assert skip["when_no_skip_matches"].startswith("Present middle.")
    assert "ordinary successor in the survey definition is lastItem" in skip["when_no_skip_matches"]
    assert all("when_no_skip_matches" not in r for r in rules if not r["before_rule"])
    effects = {rule["when_true"] for rule in rules}
    assert effects == {"Skip middle and continue at lastItem", "Continue at lastItem", "End the survey"}


def test_list_design_settings_and_read_exact_saved_questions(tmp_path):
    from edsl import QuestionBudget, QuestionDemand, QuestionDict

    budget, demand, details = QuestionBudget.example(), QuestionDemand.example(), QuestionDict.example()
    survey = Survey([budget, demand, details])
    runner = CliRunner()
    for source in (survey, survey.by(Model("test")), Results(survey=survey, data=[])):
        package = tmp_path / f"{type(source).__name__}.ep"
        source.git.save(package, sync_coop=False)
        original = package.read_bytes()

        def read(*args):
            result = runner.invoke(app, ["surveys", "questions", str(package), *args])
            assert result.exit_code == 0, result.output
            return json.loads(result.stdout)["data"]

        listed = read()["questions"]
        assert listed[0]["budget_sum"] == budget.budget_sum
        assert listed[1]["prices"] == demand.prices
        assert listed[2]["answer_keys"] == details.answer_keys
        assert listed[2]["value_types"] == details.value_types
        expected = [q.to_dict(add_edsl_version=False) for q in survey.questions]
        assert read("--full")["questions"] == expected
        subset = read("--question", details.question_name, "--question", budget.question_name)
        assert subset["question_count"] == 2
        assert subset["questions"] == [expected[0], expected[2]]
        unknown = runner.invoke(app, ["surveys", "questions", str(package),
                                      "--question", budget.question_name, "--question", "missing"])
        assert unknown.exit_code == 5
        assert demand.question_name in json.loads(unknown.stdout)["error"]["suggestion"]
        assert package.read_bytes() == original


def test_read_one_stored_definition_before_and_after_price_edit(tmp_path):
    from edsl import QuestionDemand

    question = QuestionDemand(question_name="passes", question_text="How many?", prices=[2, 4, 9])
    path = tmp_path / "prices.ep"
    Survey([question]).git.save(path, sync_coop=False)
    runner = CliRunner()
    revision = runner.invoke(app, ["surveys", "update-question", str(path), "passes",
                                   "--patch", '{"prices":[2,4,7]}'])
    assert revision.exit_code == 0, revision.output
    read = ["surveys", "questions", str(path), "--question", "passes"]
    for flags, prices in [([], [2, 4, 7]), (["--ref", "HEAD~1"], [2, 4, 9])]:
        result = runner.invoke(app, read + flags)
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout)["data"]["questions"][0]["prices"] == prices


def test_check_survey_names_every_wave_against_a_results_reference(tmp_path):
    runner = CliRunner()
    waves = []
    for name, text in [("pilot", "Ride last week?"), ("field", "Ride last month?"), ("replica", "Ride last month?")]:
        path = tmp_path / f"{name}.ep"
        Results(survey=Survey([QuestionFreeText(question_name="ride", question_text=text)]),
                data=[]).git.save(path, sync_coop=False)
        waves.append(str(path))
    pilot, field, replica = waves
    for paths in [(pilot, field), (field, pilot)]:
        result = runner.invoke(app, ["results", "check-survey", *paths, "--against", replica])
        assert result.exit_code == 5
        error = json.loads(result.stdout)["error"]
        assert error["code"] == "SURVEY_MISMATCH"
        assert [(item["results_path"], item["survey_matches"]) for item in error["details"]] == [
            (path, path == field) for path in paths
        ]
        diff = next(item for item in error["details"] if not item["survey_matches"])
        assert diff["changed_questions"][0]["differences"]["question_text"] == {
            "expected": "Ride last month?", "recorded": "Ride last week?",
        }
    result = runner.invoke(app, ["results", "check-survey", field, replica, "--against", field])
    assert result.exit_code == 0
    assert [item["results_path"] for item in json.loads(result.stdout)["data"]["comparisons"]] == [field, replica]
