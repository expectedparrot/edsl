"""Template sources are data; the same compiler and executor run every game."""

from copy import deepcopy
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.workflows import WorkflowExperiment
from edsl.workflows.live import LiveWorkflow
from edsl.workflows.templates import (
    ExperimentTemplate,
    _Expander,
    load_template,
    template_catalog,
    rehearse_template,
    route_ai_players,
)


CASES = [
    (name, r["name"])
    for name in template_catalog()
    for r in load_template(name).definition["rehearsals"]
]


def test_rehearsal_reconsiders_newly_ready_actions_before_other_participants(tmp_path):
    from edsl import Agent, QuestionMultipleChoice
    from edsl.workflows import Workflow, ExecutionPlan, human, role
    from edsl.workflows.store import SQLiteWorkflowStore

    builder = Workflow("Independent action chains")
    survey = QuestionMultipleChoice(
        question_name="action", question_text="Continue", question_options=["Continue"]
    ).to_survey()
    first = builder.step("a-first", survey, assigned_to=role("a"))
    builder.step("a-second", survey, assigned_to=role("a"), after=first)
    builder.step("b-first", survey, assigned_to=role("b"))
    experiment = WorkflowExperiment(
        builder.compile(),
        [],
        [Agent(name=name, traits={"role": name}) for name in ["a", "b"]],
        ExecutionPlan().bind(role("a"), human()).bind(role("b"), human()),
    )
    sequence = [("a-first", "a"), ("a-second", "a"), ("b-first", "b")]
    template = ExperimentTemplate(
        {
            "type": "workflow_experiment_template",
            "version": 1,
            "name": "arrival-test",
            "description": "Independent arrivals",
            "family": "Test",
            "parameters": {},
            "experiment": experiment.to_dict(),
            "rehearsals": [
                {
                    "name": "sequence",
                    "checks": [],
                    "responses": [
                        {
                            "step": step,
                            "participant": name,
                            "answers": {"action": "Continue"},
                        }
                        for step, name in sequence
                    ],
                }
            ],
        }
    )
    rehearse_template(template, "sequence", tmp_path / "run")
    store = SQLiteWorkflowStore(tmp_path / "run/workflow.sqlite")
    items = {item["id"]: item for item in store.items("experiment")}
    accepted = [
        items[event["work_item_id"]]["step_name"]
        for event in store.events("experiment")
        if event["kind"] == "work_item.submission_accepted"
    ]
    assert accepted == [step for step, _ in sequence]


@pytest.mark.parametrize("name,case", CASES)
def test_bundled_rehearsals_execute_and_verify_outcomes(name, case, tmp_path):
    receipt = rehearse_template(load_template(name), case, tmp_path / "run")
    assert receipt["status"] == "ok"
    assert receipt["model_calls"] == 0
    assert receipt["completed_items"] > 0
    saved = json.loads((tmp_path / "run/rehearsal.json").read_text())
    assert saved == receipt


@pytest.mark.parametrize("name", template_catalog())
def test_parameterized_groups_roundtrip_and_route_without_callbacks(name):
    template = load_template(name)
    parameters = {"groups": 2, "rounds": 3}
    if "endowment" in template.definition["parameters"]:
        parameters["endowment"] = 17
    if "task_count" in template.definition["parameters"]:
        parameters["task_count"] = 3
    if name == "quadratic-resource":
        # Increasing feasible effort also requires nonnegative production over
        # the enlarged range. Exercise a coherent treatment for roundtripping.
        parameters["intercept"] = 20
    experiment = template.expand(parameters)
    assert (
        WorkflowExperiment.from_dict(experiment.to_dict()).to_dict()
        == experiment.to_dict()
    )
    per_group = len(template.expand().agents)
    assert len(experiment.agents) == 2 * per_group
    original = experiment.to_dict()
    mixed = route_ai_players(experiment, count=1, model="test", service="test")
    assert [mixed.execution_plan.resolve(a.traits).kind for a in mixed.agents] == (
        ["human"] * (per_group - 1) + ["llm"]
    ) * 2
    assert len({a.name for a in mixed.agents}) == 2 * per_group
    assert experiment.to_dict() == original


@pytest.mark.parametrize(
    "parameters",
    [
        {"rounds": True},
        {"groups": 0},
        {"endowment": float("nan")},
        {"unknown": 1},
        {"rounds": 1000000},
    ],
)
def test_bad_parameters_fail_before_execution(parameters):
    with pytest.raises((ValueError, TypeError)):
        load_template("dictator").expand(parameters)


def test_custom_template_needs_only_new_data_file(tmp_path):
    data = deepcopy(load_template("ultimatum").definition)
    data["name"] = "my-allocation-study"
    data["parameters"]["endowment"]["default"] = 24
    path = tmp_path / "custom.json"
    path.write_text(json.dumps(data))
    runner = CliRunner()
    saved = tmp_path / "experiment.json"
    result = runner.invoke(
        app,
        [
            "orchestration",
            "templates",
            "build",
            str(path),
            "--output",
            str(saved),
            "--ai-players",
            "1",
            "--model",
            "test",
            "--service",
            "test",
        ],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["status"] == "ok"
    experiment = WorkflowExperiment.load(saved)
    assert experiment.metadata["template"]["parameters"]["endowment"] == 24
    assert experiment.workflow.steps[0].survey.questions[0].max_value == 24
    shown = runner.invoke(app, ["orchestration", "templates", "show", str(path)])
    assert json.loads(shown.output)["data"]["name"] == "my-allocation-study"


def test_trust_displays_realized_bounds_and_preserves_them_on_resume(tmp_path):
    experiment = load_template("trust").expand({"rounds": 1})
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        work = run.snapshot("group-1-sender")["items"][0]
        run.submit("group-1-sender", work["id"], {"sent": 2})
        turn = run.snapshot("group-1-trustee")["items"][0]
        assert turn["questions"][0]["max_value"] == 6
        with pytest.raises(ValueError):
            run.submit("group-1-trustee", turn["id"], {"returned": 7})
        assert run.store.item_answers(turn["id"]) is None
        frozen = run.store.rendered_item(turn["id"])
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        assert run.store.rendered_item(turn["id"]) == frozen
        run.submit("group-1-trustee", turn["id"], {"returned": 6})
        text = run.snapshot("group-1-sender")["items"][0]["questions"][0][
            "question_text"
        ]
        assert "Your payoff is 14 tokens" in text
    finally:
        run.close()


def test_group_private_outcomes_do_not_cross(tmp_path):
    experiment = load_template("dictator").expand({"groups": 2, "rounds": 1})
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        for group, transfer in [(1, 2), (2, 7)]:
            name = f"group-{group}-dictator"
            run.submit(
                name, run.snapshot(name)["items"][0]["id"], {"transfer": transfer}
            )
        first = run.snapshot("group-1-recipient")["items"][0]["questions"][0][
            "question_text"
        ]
        second = run.snapshot("group-2-recipient")["items"][0]["questions"][0][
            "question_text"
        ]
        assert "Your payoff is 2 tokens" in first
        assert "Your payoff is 7 tokens" not in first
        assert "Your payoff is 7 tokens" in second
        assert "Your payoff is 2 tokens" not in second
    finally:
        run.close()


@pytest.mark.parametrize(
    "data",
    [
        {"$param": "absent"},
        {"$python": "print(1)"},
        {"$for": {"var": "x", "range": [1, 100000]}, "body": []},
        {"$if": 1, "then": {}, "else": {}},
        {"$let": {"x": 2}, "body": {"$param": "x"}},
    ],
)
def test_expansion_rejects_unknown_code_unbounded_loops_and_shadowing(data):
    with pytest.raises(ValueError):
        _Expander().expand(data, {"x": 1})


def test_rehearsal_catches_wrong_payoffs(tmp_path):
    data = deepcopy(load_template("ultimatum").definition)
    data["rehearsals"][0]["expected_derived"]["g1-r1-outcome"]["proposer"] = 999
    with pytest.raises(ValueError, match="Incorrect outcome"):
        rehearse_template(ExperimentTemplate(data), "accept", tmp_path / "run")
    assert not (tmp_path / "run/rehearsal.json").exists()


def test_template_ai_prompt_recalls_own_bid_and_private_feedback(tmp_path):
    template = load_template("first-price-auction")
    experiment, case = template.rehearsal("distinct")
    experiment = route_ai_players(
        experiment,
        count=1,
        model="test",
        service="test",
        parameters={"canned_response": {"bid": "3", "acknowledge": "Continue"}},
    )
    responses = {(r["step"], r["participant"]): r["answers"] for r in case["responses"]}
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        for _ in range(20):
            for name in run.tokens:
                for task in run.snapshot(name)["items"]:
                    run.submit(name, task["id"], responses[(task["step"], name)])
            while run.advance_automatic():
                pass
            if run.store.instance_status("experiment") == "completed":
                break
        assert run.store.instance_status("experiment") == "completed"
        prompts = []
        for path in (tmp_path / "run/results").glob("*.json"):
            result = json.loads(path.read_text())["data"][0]
            prompts.append(json.dumps(result["prompt"]))
        history = [text for text in prompts if "Your previous experience" in text]
        assert len(history) == 1  # Round-two bid, not the feedback acknowledgement.
        assert "Your answer: 3" in history[0]
        assert "Your payoff is 0 tokens" in history[0]
        assert "Your private value is 6 tokens" in history[0]
        assert "Your private value is 10 tokens" not in history[0]
        assert "Your answer: 5" not in history[0]
    finally:
        run.close()
