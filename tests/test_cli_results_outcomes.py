import json


def test_legacy_failure_and_human_presentation_evidence():
    from edsl.cli_commands.results_outcomes import _outcome

    row = {"comments_dict": {"q_comment": "Task failed with exception: timeout"},
           "validated_dict": {"q_validated": False}}
    assert _outcome(row, "q")["status"] == "failed"
    human = {"raw_model_response": {"q_question_presented": False}}
    assert _outcome(human, "q")["status"] == "skipped"
    human["answer"] = {"q": 0}
    assert _outcome(human, "q")["status"] == "answered"

import pytest
from click.testing import CliRunner

from edsl import Agent, Model, QuestionFreeText, Results, Scenario, Survey
from edsl.__main__ import app
from edsl.results import Result


@pytest.fixture
def package(tmp_path):
    survey = Survey([QuestionFreeText(question_name="q", question_text="Ready?")])
    cases = [
        (False, True, {"provider_calls_attempted": 1}),
        (None, None, {"task_status": "skipped", "provider_calls_attempted": 0}),
        (None, False, {"task_status": "blocked", "failure": {"stage": "scheduling"}}),
        (None, False, {"failure": {"stage": "validation", "code": "VALIDATION_ERROR"}}),
        (None, False, {}),
        (None, None, {}),
    ]
    rows = [
        Result(
            agent=Agent(),
            model=Model("test"),
            scenario=Scenario({"visit": f"{index:03d}"}),
            iteration=0,
            answer={"q": answer},
            validated_dict={"q_validated": valid},
            raw_model_response={"q_response_metadata": metadata} if metadata else {},
        )
        for index, (answer, valid, metadata) in enumerate(cases)
    ]
    path = tmp_path / "results.ep"
    Results(survey=survey, data=rows).git.save(path, sync_coop=False)
    return path


def test_classify_saved_evidence_and_keep_lexical_ids(package):
    original = package.read_bytes()
    run = CliRunner().invoke(
        app, ["results", "outcomes", str(package), "--column", "scenario.visit"]
    )
    assert run.exit_code == 0, run.output
    data = json.loads(run.output)["data"]
    rows = data["rows"]
    assert [r["status"] for r in rows] == [
        "answered",
        "skipped",
        "blocked",
        "failed",
        "unvalidated",
        "unknown",
    ]
    assert rows[0]["answer"] is False
    assert rows[0]["columns"]["scenario.visit"] == "000"
    assert rows[1]["provider_calls_attempted"] == 0
    assert rows[3]["failure_code"] == "VALIDATION_ERROR"
    assert rows[-1]["provider_calls_attempted"] is None
    assert (
        json.loads(run.output)["warnings"][0]["code"] == "UNKNOWN_PROVIDER_CALL_COUNT"
    )
    assert original == package.read_bytes()


def test_counts_cover_all_pages(package):
    run = CliRunner().invoke(
        app,
        [
            "results",
            "outcomes",
            str(package),
            "--question",
            "q",
            "--offset",
            "3",
            "--limit",
            "1",
        ],
    )
    data = json.loads(run.output)["data"]
    assert data["total"] == sum(data["outcome_counts"].values()) == 6
    assert data["returned"] == 1
    assert data["rows"][0]["row_index"] == 3


@pytest.mark.parametrize("flag", ["--question", "--column"])
def test_reject_missing_field(package, flag):
    run = CliRunner().invoke(app, ["results", "outcomes", str(package), flag, "absent"])
    assert run.exit_code == 2
    assert json.loads(run.output)["error"]["code"] == "USAGE_ERROR"


def test_blocked_question_keeps_same_interview_failure_context(tmp_path):
    questions = [
        QuestionFreeText(question_name=name, question_text=name)
        for name in ("gate", "follow")
    ]
    row = Result(
        agent=Agent(),
        model=Model("test"),
        scenario=Scenario(),
        iteration=0,
        answer={"gate": None, "follow": None},
        raw_model_response={
            "gate_response_metadata": {
                "failure": {"stage": "validation", "code": "INVALID"}
            },
            "follow_response_metadata": {
                "task_status": "blocked",
                "provider_calls_attempted": 0,
            },
        },
    )
    path = tmp_path / "r.ep"
    Results(survey=Survey(questions), data=[row]).git.save(path, sync_coop=False)
    run = CliRunner().invoke(
        app, ["results", "outcomes", str(path), "--question", "follow"]
    )
    assert run.exit_code == 0, run.output
    envelope = json.loads(run.output)
    assert envelope["warnings"] == []
    assert envelope["data"]["rows"][0]["other_failures_in_interview"] == [
        {"question": "gate", "failure_stage": "validation", "failure_code": "INVALID"}
    ]


def test_historical_skip_marker_needs_no_response_or_call_evidence():
    from edsl.cli_commands.results_outcomes import _outcome

    row = {
        "answer": {"q": None},
        "validated_dict": {"q_validated": False},
        "comments_dict": {"q_comment": "Question skipped."},
    }
    assert _outcome(row, "q")["status"] == "skipped"
    row["raw_model_response"] = {"q_response_metadata": {"provider_calls_attempted": 1}}
    assert _outcome(row, "q")["status"] == "unvalidated"


def test_file_option_matches_positional_path(package):
    runner = CliRunner()
    prefix = ["results", "outcomes"]
    positional = runner.invoke(app, [*prefix, str(package)])
    named = runner.invoke(app, [*prefix, "--file", str(package)])
    assert named.exit_code == positional.exit_code == 0
    assert json.loads(named.output) == json.loads(positional.output)
    for args in ([], [str(package), "--file", str(package)]):
        result = runner.invoke(app, [*prefix, *args])
        assert result.exit_code == 2
        assert json.loads(result.output)["error"]["code"] == "USAGE_ERROR"


def test_failure_reasons_cover_every_page_and_older_files():
    from edsl.cli_commands.results_outcomes import _outcome

    failure = {"code": "UNKNOWN", "message": "Request timed out."}
    row = {"raw_model_response": {"q_response_metadata": {"failure": failure}}}
    assert _outcome(row, "q")["failure_message"] == "Request timed out."
    legacy = {
        "comments_dict": {"q_comment": "Task failed with exception: timeout"},
        "validated_dict": {"q_validated": False},
    }
    assert "timeout" in _outcome(legacy, "q")["failure_message"]
    answered = {"answer": {"q": "x"}, "comments_dict": {"q_comment": "Why I chose x"}}
    assert _outcome(answered, "q")["failure_message"] is None


def test_failure_reasons_are_counted_before_pagination(package):
    result = CliRunner().invoke(
        app, ["results", "outcomes", str(package), "--limit", "1"]
    )
    data = json.loads(result.stdout)["data"]
    assert data["returned"] == 1
    assert sum(r["count"] for r in data["failure_reasons"]) == data["outcome_counts"]["failed"]


def test_local_validation_failure_keeps_its_reason():
    from edsl.cli_commands.results_outcomes import _outcome

    reason = "Question answer validation failed."
    row = {"answer": {"q": None}, "comments_dict": {"q_comment": reason},
           "validated_dict": {"q_validated": False}}
    assert _outcome(row, "q")["status"] == "unvalidated"
    assert _outcome(row, "q")["failure_message"] == reason
    row["answer"]["q"] = "x"
    assert _outcome(row, "q")["failure_message"] is None
