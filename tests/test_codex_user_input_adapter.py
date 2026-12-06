"""Real EDSL CLI round trips with scripted native Codex form replies."""

import asyncio
import json
from pathlib import Path

from click.testing import CliRunner
import pytest
from edsl import Survey, QuestionMultipleChoice, QuestionCheckBox, QuestionFreeText
from edsl.__main__ import app
from edsl.harnesses.codex.adapter import Adapter, codex_form, forms
from edsl.harnesses.codex.launch import command


@pytest.fixture
def bridge(tmp_path):
    def cli(ep, cwd, args, **env):
        # CliRunner does not chdir like subprocess.run; fixtures use abs paths.
        result = CliRunner().invoke(app, args, env=env)
        data = json.loads(result.output)
        if result.exit_code or data["status"] != "ok":
            error = data["error"]
            raise forms.CLIError(error["code"], error["message"])
        return data

    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name="goal",
                question_text="Goal?",
                question_options=["Bread, cakes", "Service"],
            ),
            QuestionCheckBox(
                question_name="topics",
                question_text="Topics?",
                question_options=["Bread, cakes", "Service"],
                min_selections=1,
            ),
            QuestionFreeText(question_name="notes", question_text="Notes?"),
        ]
    )
    survey.git.save(tmp_path / "survey.ep")
    return Adapter("ep", tmp_path / "private", tmp_path, "session-1", cli), tmp_path


def accepted(**content):
    return {"action": "accept", "content": content}


def run(bridge, replies, start=True):
    service, work = bridge
    calls = []
    answers = iter(replies)

    async def elicit(message, schema):
        calls.append((message, schema))
        return next(answers)

    args = (str(work / "survey.ep"), str(work / "answers.json")) if start else ()
    result = asyncio.run(service.administer(elicit, *args))
    return result, calls


def complete():
    return [
        accepted(answer="Bread, cakes"),
        accepted(answer_0000=True, answer_0001=False),
        accepted(answer="café\nDemo only"),
        accepted(action="Submit answers"),
    ]


def test_native_controls_round_trip(bridge):
    result, calls = run(bridge, complete())
    assert result["status"] == "complete"
    assert len(calls) == 4  # Three answers, then one final review.
    assert all("navigation" not in schema["properties"] for _, schema in calls)
    assert calls[0][1]["properties"]["answer"]["enum"] == ["Bread, cakes", "Service"]
    assert calls[1][1]["properties"]["answer_0000"]["type"] == "boolean"
    assert calls[1][1]["properties"]["answer_0000"]["title"] == "Bread, cakes"
    assert calls[2][1]["properties"]["answer"]["type"] == "string"
    assert result["user_survey_response"]["answers"] == {
        "goal": "Bread, cakes",
        "topics": ["Bread, cakes"],
        "notes": "café\nDemo only",
    }
    saved = json.loads((bridge[1] / "answers.json").read_text())
    assert saved["answers"] == result["user_survey_response"]["answers"]
    assert saved["request_id"] == result["user_survey_response"]["request_id"]


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"answer_0000": True},
        {"answer_0000": "true", "answer_0001": False},
        {"answer_0000": False, "answer_0001": False},
    ],
)
def test_missing_invalid_or_out_of_bounds_checkbox_decisions_repeat(bridge, bad):
    replies = complete()
    replies.insert(1, accepted(**bad))
    result, calls = run(bridge, replies)
    assert result["status"] == "complete"
    assert "Please provide a valid answer" in calls[2][0]


@pytest.mark.parametrize("dismiss", ["decline", "cancel"])
def test_pause_restart_and_resume(bridge, dismiss):
    result, _ = run(
        bridge, [accepted(answer="Service"), {"action": dismiss}, {"action": "cancel"}]
    )
    assert result["status"] == "paused"
    assert not (bridge[1] / "answers.json").exists()
    old, work = bridge
    resumed = Adapter(old.ep, old.root, work, old.session_id, old.run_cli)
    result, calls = run(
        (resumed, work),
        [
            {"action": "cancel"},
            accepted(action="Skip this question"),
            accepted(answer=""),
            accepted(action="Submit answers"),
        ],
        False,
    )
    assert calls[0][0].startswith("Question 2/3")
    assert result["user_survey_response"]["skipped"] == ["topics"]


def test_pending_request_cannot_be_replaced(bridge):
    run(bridge, [{"action": "decline"}])
    result, calls = run(bridge, [])
    assert result["status"] == "pending" and not calls


def test_cancel_requires_confirmation(bridge):
    result, _ = run(
        bridge,
        [
            {"action": "cancel"},
            accepted(action="Cancel survey"),
            accepted(action="Cancel survey"),
        ],
    )
    assert result["user_survey_response"]["status"] == "cancelled"
    assert result["user_survey_response"]["answers"] == {}


def test_lost_acknowledgement_retries_exact_submission(bridge):
    service, work = bridge
    cli = service.run_cli
    lost = False

    def lose_ack(ep, cwd, args, **env):
        nonlocal lost
        result = cli(ep, cwd, args, **env)
        if args[:2] == ["user-input", "respond"] and not lost:
            lost = True
            raise forms.CLIError("INVALID_CLI_OUTPUT", "Lost acknowledgement")
        return result

    service.run_cli = lose_ack
    result, _ = run(bridge, complete())
    assert result["status"] == "error"
    receipt = (work / "answers.json").read_bytes()
    restarted = Adapter(service.ep, service.root, work, service.session_id, cli)
    result, calls = run((restarted, work), [], False)
    assert result["status"] == "complete" and not calls
    assert (work / "answers.json").read_bytes() == receipt


def test_session_isolation(bridge):
    service, work = bridge
    run(bridge, [{"action": "decline"}])
    other = Adapter(service.ep, service.root, work, "other", service.run_cli)
    result, calls = run((other, work), [], False)
    assert result["status"] == "idle" and not calls


def test_no_forms_does_not_submit(bridge):
    result, _ = run(bridge, [])
    assert result["status"] == "error"
    assert not (bridge[1] / "answers.json").exists()


def test_launcher_binds_workspace_without_global_config(tmp_path):
    args = command(
        "/path with space/ep", tmp_path, tmp_path, "session", python="/test/python"
    )
    assert "--no-daemon" in args
    config = [args[i + 1] for i, value in enumerate(args[:-1]) if value == "-c"]
    server_args = json.loads(next(x.split("=", 1)[1] for x in config if ".args=" in x))
    assert server_args[server_args.index("--ep") + 1] == "/path with space/ep"
    assert server_args[server_args.index("--workspace") + 1] == str(tmp_path)
    assert not any("approval" in x or "sandbox" in x for x in config)


def test_escape_actions_can_return_to_question_without_submitting(bridge):
    replies = [{"action": "cancel"}, accepted(action="Back to question"), *complete()]
    result, calls = run(bridge, replies)
    assert result["status"] == "complete"
    assert calls[1][0] == "Survey actions"
    assert calls[0] == calls[2]


def test_escape_twice_pauses_without_answer(bridge):
    result, calls = run(bridge, [{"action": "cancel"}, {"action": "cancel"}])
    assert result["status"] == "paused"
    assert len(calls) == 2
    assert not (bridge[1] / "answers.json").exists()
