import json

import pytest
from click.testing import CliRunner

from edsl import Question, Survey
from edsl.__main__ import app


def invoke(*argv, stdin=None, code=0):
    result = CliRunner().invoke(app, list(map(str, argv)), input=stdin)
    assert result.exit_code == code, (result.output, result.exception)
    return json.loads(result.stdout)


@pytest.fixture
def survey(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    s = Survey(
        [
            Question(
                "multiple_choice",
                question_name="consent",
                question_text="Agree?",
                question_options=["Yes", "No"],
            ),
            Question("free_text", question_name="why", question_text="Why?"),
        ]
    )
    s.add_stop_rule("consent", "{{ consent.answer }} == 'No'")
    s.git.save("form.ep", sync_coop=False)
    return s


def test_direct_answer(survey):
    args = (
        "surveys",
        "take",
        "form.ep",
        "--answers",
        "-",
        "--respondent",
        "coding-agent",
        "-o",
        "row.ep",
    )
    raw = json.dumps({"consent": "Yes", "why": "A supplied answer."})
    result = invoke(*args, stdin=raw)
    assert result["data"]["answered"] == 2
    rows = invoke(
        "results",
        "select",
        "row.ep",
        "--column",
        "answer.*",
        "--column",
        "agent.respondent_kind",
    )
    assert rows["data"]["data"] == [
        {
            "answer.consent": "Yes",
            "answer.why": "A supplied answer.",
            "agent.respondent_kind": "coding-agent",
        }
    ]
    invoke(*args, stdin=raw, code=2)


def test_partial_and_skipped(survey):
    args = ("surveys", "take", "form.ep", "--answers", "-", "-o", "row.ep")
    for invalid in [
        {"bad": 1},
        {"consent": "invalid"},
        {"consent": "No", "why": "skipped"},
        {"consent": "Yes"},
    ]:
        invoke(*args, stdin=json.dumps(invalid), code=5)
    invoke(*args, "--partial", stdin='{"consent":"Yes"}')
    invoke(*args[:-1], "stop.ep", stdin='{"consent":"No"}')
    for path in ["row.ep", "stop.ep"]:
        row = invoke("results", "select", path, "--column", "answer.why")
        assert row["data"]["data"][0]["answer.why"] is None


def test_resume_between_questions(survey, tmp_path):
    args = ("surveys", "take", "form.ep", "--draft", "work.json")
    start = invoke(*args, "--respondent", "coding-agent")["data"]
    assert start["next"]["name"] == "consent"
    invoke(*args, "--answers", "-", stdin='{"consent":"Yes"}')
    assert invoke(*args)["data"]["next"]["name"] == "why"
    before = (tmp_path / "work.json").read_bytes()
    invoke(*args, "--answers", "-", stdin='{"consent":"INVALID"}', code=5)
    assert (tmp_path / "work.json").read_bytes() == before
    invoke(*args, "--answers", "-", stdin='{"why":"First reading"}')
    done = invoke(*args, "--answers", "-", stdin='{"why":"Checked the appendix"}')[
        "data"
    ]
    assert done["next"] is None
    invoke(*args, "--respondent", "human", code=5)
    result = invoke(*args, "-o", "answers.ep")["data"]
    assert result["respondent"] == "coding-agent"
    rows = invoke("results", "select", "answers.ep", "--column", "answer.why")
    assert rows["data"]["data"][0]["answer.why"] == "Checked the appendix"
    assert invoke(*args, "--clear", "why")["data"]["remaining"] == ["why"]
    survey.add_question(
        Question("free_text", question_name="more", question_text="More?")
    )
    survey.git.save("changed.ep", sync_coop=False)
    invoke("surveys", "take", "changed.ep", "--draft", "work.json", code=5)


def test_unstable_route_is_not_resumed(tmp_path):
    s = Survey(
        [
            Question("free_text", question_name="intro", question_text="Explain."),
            Question("free_text", question_name="more", question_text="More?"),
        ]
    )
    s.add_stop_rule("intro", "random() < 0.5")
    s.git.save(str(tmp_path / "random.ep"), sync_coop=False)
    draft = tmp_path / "work.json"
    invoke("surveys", "take", tmp_path / "random.ep", "--draft", draft, code=5)
    assert not draft.exists()
