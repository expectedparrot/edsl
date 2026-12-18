"""Context inspection distinguishes optional review from semantic validation."""

import json
from types import SimpleNamespace

from click.testing import CliRunner
import pytest
from edsl import QuestionFreeText, Survey
from edsl.__main__ import app
from edsl.cli_commands.orchestration_context import context_inventory
from edsl.workflows.templates import load_template


def test_cli_exposes_missing_wage_context_without_changing_definition(tmp_path):
    path = tmp_path / "experiment.json"
    load_template("costly-signaling").expand().save(path)
    before = path.read_bytes()
    result = CliRunner().invoke(
        app, ["orchestration", "context", "--file", str(path), "--step", "g1-r1-offer"]
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert data["review_items"] == [
        {
            "code": "NO_PRIOR_QUESTION_MEMORY",
            "step": "g1-r1-offer",
            "question": "wage",
            "earlier_questions": ["offer"],
            "message": "This later model call has no declared earlier-question memory. Check whether earlier instructions, information or answers are needed.",
        }
    ]
    assert data["model_calls"] == 0 and path.read_bytes() == before
    bad = CliRunner().invoke(
        app, ["orchestration", "context", "--file", str(path), "--step", "absent"]
    )
    assert (
        bad.exit_code == 2 and json.loads(bad.output)["error"]["code"] == "USAGE_ERROR"
    )


def test_memory_is_not_inferred_from_question_text_or_other_context():
    survey = Survey(
        [
            QuestionFreeText(question_name="first", question_text="Instructions."),
            QuestionFreeText(
                question_name="second", question_text="Explain {{ first.answer }}."
            ),
        ]
    )
    step = SimpleNamespace(
        name="decide", survey=survey, participant_history=[], reads=[], metadata={}
    )
    exp = SimpleNamespace(workflow=SimpleNamespace(name="Fixture", steps=[step]))
    assert len(context_inventory(exp)["review_items"]) == 1
    survey.add_targeted_memory("second", "first")
    data = context_inventory(exp)
    assert not data["review_items"]
    assert data["steps"][0]["questions"][1]["memory_questions"] == ["first"]


def test_history_and_live_state_remain_distinct():
    from test_live_observations import observation_experiment

    data = context_inventory(observation_experiment())
    move, recall = data["steps"]
    assert move["live_observation_targets"] == ["ledger"]
    assert move["state_reads"] == [{"state_id": "observations", "target": "ledger"}]
    assert not move["participant_history"]
    assert len(recall["participant_history"]) == 1
    assert not recall["live_observation_targets"]
    assert not data["review_items"]


def test_context_inspection_is_allowed_in_local_batches(tmp_path):
    from edsl.cli_commands.orchestration_author_batch import read_commands

    command = ["orchestration", "context", "--file", "experiment.json"]
    path = tmp_path / "commands.jsonl"
    path.write_text(json.dumps(command) + "\n")
    assert read_commands(path) == [command]
