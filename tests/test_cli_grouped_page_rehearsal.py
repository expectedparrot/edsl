import csv
import json
import shlex

import pytest
from click.testing import CliRunner

from edsl import Model, QuestionFreeText, QuestionMultipleChoice, Survey, SurveyMessage
from edsl.__main__ import app
from edsl.instructions import Instruction
from edsl.questions.question_thinking import thinking_question


@pytest.fixture
def form(tmp_path):
    def choice(name, choices):
        return QuestionMultipleChoice(
            question_name=name, question_text=name, question_options=choices
        )

    def background(name):
        return thinking_question(choice(name, ["Yes", "No"]), model=Model("test"))

    survey = Survey(
        [
            Instruction(name="intro", text="Please read."),
            SurveyMessage(question_name="welcome", question_text="Welcome."),
            background("internal"),
            choice("apply", ["Yes", "No"]),
            background("qualifies"),
            QuestionFreeText(question_name="details", question_text="Details?"),
            SurveyMessage(question_name="done", question_text="Thank you."),
        ]
    )
    survey.add_rule("apply", "{{ apply.answer }} == 'No'", "done")
    survey.add_rule("qualifies", "{{ qualifies.answer }} == 'No'", "done")
    for group, first, last in [
        ("entry", "welcome", "apply"),
        ("decision", "qualifies", "qualifies"),
        ("detail", "details", "details"),
        ("closing", "done", "done"),
    ]:
        survey.add_question_group(first, last, group)
    path = tmp_path / "saved.ep"
    survey.git.save(path, sync_coop=False)
    schema = tmp_path / "web.json"
    schema.write_text('{"survey":{"presentation":"group"}}')
    return path, schema


def run(form, *options, code=0):
    path, schema = form
    result = CliRunner().invoke(
        app,
        [
            "surveys",
            "check-paths",
            str(path),
            "--schema",
            str(schema),
            *map(str, options),
        ],
    )
    assert result.exit_code == code, result.output
    return json.loads(result.output)


def test_trace_visible_pages_and_reached_hidden_outcomes(form, tmp_path, monkeypatch):
    from edsl.base.git_accessor import GitBackedInstanceAccessor

    def no_sync(*args, **kwargs):
        pytest.fail("A local rehearsal attempted a Coop request.")

    monkeypatch.setattr(
        GitBackedInstanceAccessor, "_coop_pull_if_remote_updated", no_sync
    )
    before = [p.read_bytes() for p in form]
    filename = tmp_path / "routes.json"
    filename.write_text(
        json.dumps(
            {
                "qualified": {"apply": "Yes", "qualifies": "Yes"},
                "declined": {"apply": "Yes", "qualifies": "No"},
                "leaves": {"apply": "No"},
            }
        )
    )
    output = tmp_path / "review.csv"
    data = run(form, "--routes", filename, "--page-csv", output)["data"]
    a, b, c = data["routes"]
    assert [p["items"] for p in a["pages"]] == [
        ["intro", "welcome", "apply"],
        ["details"],
        ["done"],
    ]
    assert (
        [p["items"] for p in b["pages"]]
        == [p["items"] for p in c["pages"]]
        == [["intro", "welcome", "apply"], ["done"]]
    )
    assert (
        a["background_questions"]
        == b["background_questions"]
        == ["internal", "qualifies"]
    )
    assert c["background_questions"] == ["internal"]
    assert data["saved"]["row_count"] == 7
    with output.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert rows[0] == {
        "route": "qualified",
        "page": "1",
        "items": "intro welcome apply",
    }
    assert rows[-1] == {"route": "leaves", "page": "2", "items": "done"}
    assert [p.read_bytes() for p in form] == before


def test_check_expected_visible_pages_with_background_value(form):
    steps = [
        {"page": ["welcome", "apply"], "answers": {"apply": "Yes"}},
        {"page": ["done"]},
    ]
    spec = {"short": {"background_answers": {"qualifies": "No"}, "pages": steps}}
    assert run(form, "--paths", json.dumps(spec))["data"]["passed_paths"] == ["short"]
    spec["short"]["background_answers"]["qualifies"] = "Yes"
    assert (
        "short, page 2"
        in run(form, "--paths", json.dumps(spec), code=5)["error"]["message"]
    )


def test_reject_missing_or_unknown_samples_without_replacing_files(form, tmp_path):
    dest = tmp_path / "report.csv"
    dest.write_text("previous")
    for route, message in [
        ({"apply": "Yes"}, "background outcome"),
        ({}, "respondent answer"),
        ({"applies": "Yes"}, "unknown answer keys"),
    ]:
        issue = run(
            form, "--routes", json.dumps({"test": route}), "--page-csv", dest, code=5
        )
        assert message in issue["error"]["message"] and dest.read_text() == "previous"
    source = tmp_path / "routes.json"
    source.write_text('{"leaves":{"apply":"No"}}')
    for path in [*form, source]:
        original = path.read_bytes()
        assert (
            run(form, "--routes", source, "--page-csv", path, code=5)["status"]
            == "error"
        )
        assert path.read_bytes() == original


def test_compact_question_list_identifies_the_staff_only_questions(form):
    path, _ = form
    result = CliRunner().invoke(app, ["surveys", "questions", str(path)])
    assert result.exit_code == 0, result.output
    questions = json.loads(result.output)["data"]["questions"]
    assert [
        q["question_name"]
        for q in questions
        if q.get("humanize_visibility") == "background"
    ] == ["internal", "qualifies"]


def test_survey_inspection_points_to_a_working_rehearsal(form):
    path, schema = form
    renamed = path.with_name("a visitor's survey.ep")
    path.rename(renamed)
    runner = CliRunner()
    shown = runner.invoke(app, ["surveys", "show", str(renamed)])
    assert shown.exit_code == 0, shown.output
    guide = json.loads(shown.output)["data"]["grouped_presentation"]
    assert guide["group_count"] == 4
    command = shlex.split(guide["command_template"])
    assert command[:4] == ["ep", "surveys", "check-paths", str(renamed)]
    command[command.index("SETTINGS.json")] = str(schema)
    command[command.index("ANSWERS.json")] = '{"declined":{"apply":"No"}}'
    command[-1] = str(path.parent / "screens.csv")
    checked = runner.invoke(app, command[1:])
    assert checked.exit_code == 0, checked.output
    assert json.loads(checked.output)["data"]["saved"]["row_count"] == 2
