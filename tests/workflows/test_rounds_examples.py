"""Exercise the shared-state examples distributed with the orchestration skill."""

import json
import runpy
from pathlib import Path

import pytest

from edsl.sharedstate import SQLiteStateBackend
from edsl.workflows import SQLiteWorkflowStore, WorkflowExperiment


@pytest.fixture
def fixtures(tmp_path):
    script = (
        Path(__file__).resolve().parents[2]
        / "edsl/skills/edsl-orchestration/scripts/rounds.py"
    )
    folder = tmp_path / "examples"
    runpy.run_path(str(script))["build"](folder)
    return folder


def load(folder, name):
    experiment = WorkflowExperiment.load(folder / f"{name}.json")
    replies = json.loads((folder / f"{name}-answers.json").read_text())
    return experiment, replies


def renders(run):
    store = SQLiteWorkflowStore(run / "workflow.sqlite")
    return {
        (item["step_name"], item["participant_id"]): store.rendered_item(item["id"])
        for item in store.items("experiment")
    }


@pytest.mark.parametrize("accept", ["Yes", "No"])
def test_negotiation_resume_and_visibility(fixtures, accept):
    experiment, rows = load(fixtures, "negotiation")
    rows[-1]["answers"]["accept"] = accept
    run = fixtures / "chat"
    first = experiment.run(run, responses=rows)
    assert first["status"] == "paused" and first["completed_items"] == 1
    assert renders(run)["reply", "Alex"] is None
    restored = WorkflowExperiment.load(run / "experiment.json")
    finished = restored.run(run, responses=rows, resume=True)
    assert finished["status"] == "completed" and finished["completed_items"] == 3
    state = SQLiteStateBackend(restored.states[0], run / "state-0.sqlite")
    assert state.snapshot("bike-01").state["chat"]["turns"] == [
        {"speaker": "Robin", "message": "I offer 100."},
        {"speaker": "Alex", "message": "My final price is 110."},
        {"speaker": "Robin", "message": accept},
    ]
    assert state.snapshot("bike-02").state["chat"]["turns"] == []
    views = renders(run)
    for (_, speaker), view in views.items():
        mine, other = (
            ("ceiling 130", "floor 90")
            if speaker == "Robin"
            else ("floor 90", "ceiling 130")
        )
        assert mine in view["survey"]["questions"][0]["question_text"]
        assert other not in json.dumps(view)
    assert (
        "I offer 100."
        in views["reply", "Alex"]["survey"]["questions"][0]["question_text"]
    )
    assert (
        "My final price is 110."
        in views["decide", "Robin"]["survey"]["questions"][0]["question_text"]
    )


def test_private_follow_up_by_id_with_attrition(fixtures):
    experiment, rows = load(fixtures, "follow-up")
    run = fixtures / "panel"
    result = experiment.run(run, responses=list(reversed(rows)))
    assert result["status"] == "completed" and result["completed_items"] == 6
    views = renders(run)
    assert ("revise", "P02") not in views
    for participant, prior, others in [
        ("P01", "510", ["690", "840"]),
        ("P03", "840", ["510", "690"]),
    ]:
        view = views["revise", participant]
        question = view["survey"]["questions"][0]["question_text"]
        assert prior in question and "panel mean was 680 orders" in question
        payload = json.dumps([view["survey"], view["shared_state"]])
        assert all(value not in payload for value in others)


def test_duplicate_follow_up_cannot_replace_another_reply(fixtures):
    experiment, rows = load(fixtures, "follow-up")
    with pytest.raises(ValueError, match="duplicate replay response"):
        experiment.run(fixtures / "duplicate", responses=rows + [rows[0]])
