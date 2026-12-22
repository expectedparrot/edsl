"""Live delivery preserves workflow, state, participant, and restart contracts."""

import json
from dataclasses import replace

import pytest

from edsl import Agent, QuestionNumerical, Survey
from edsl.workflows import ExecutionPlan, Workflow, WorkflowExperiment, human, llm, role
from edsl.workflows.live import LiveWorkflow, create_live_app
from edsl.workflows.live_example import public_goods_experiment


@pytest.fixture
def runtime(tmp_path):
    run = LiveWorkflow(public_goods_experiment(), tmp_path / "run")
    yield run
    run.close()


def item(run, participant):
    return run.snapshot(participant)["items"][0]


def test_round_barrier_payoffs_and_exactly_once(runtime):
    names = list(runtime.tokens)
    original = item(runtime, names[0])
    for name, amount in zip(names[:3], [1, 2, 3]):
        runtime.submit(name, item(runtime, name)["id"], {"contribution": amount})
    assert not runtime.advance_automatic()
    assert runtime.snapshot(names[0])["items"] == []
    assert "Round 1 results" not in json.dumps(runtime.snapshot(names[3]))
    for name in names:
        row = runtime.store.items(runtime.instance_id, step_name="group-1-contribute-1")
        saved = runtime.store.rendered_item(
            next(r["id"] for r in row if r["participant_id"] == name)
        )
        assert saved["shared_state"]["game"]["contributions"] == {}
    runtime.submit(names[0], original["id"], {"contribution": 1})
    with pytest.raises(ValueError, match="different"):
        runtime.submit(names[0], original["id"], {"contribution": 9})
    runtime.submit(names[3], item(runtime, names[3])["id"], {"contribution": 4})
    assert runtime.advance_automatic()
    state = runtime.backends["public-goods"].snapshot("group-1/round-1").state["game"]
    assert state == {
        "contributions": dict(zip(names, [1, 2, 3, 4])),
        "total": 10,
        "settled": True,
    }
    for name, payoff in zip(names, [14, 13, 12, 11]):
        feedback = item(runtime, name)
        assert f"Your payoff is {payoff}" in feedback["questions"][0]["question_text"]
        runtime.submit(name, feedback["id"], {"acknowledge": "Continue"})
    assert all(
        "Round 2 of 2" in item(runtime, n)["questions"][0]["question_text"]
        for n in names
    )


@pytest.mark.parametrize(
    "answers",
    [
        {"contribution": -1},
        {"contribution": 11},
        {"contribution": True},
        {"contribution": float("nan")},
        {},
        {"contribution": 1, "extra": 2},
    ],
)
def test_invalid_answer_has_no_submission_or_state_effect(runtime, answers):
    name = next(iter(runtime.tokens))
    work = item(runtime, name)
    with pytest.raises(ValueError):
        runtime.submit(name, work["id"], answers)
    assert runtime.store.submission_intent(work["id"]) is None
    assert (
        runtime.backends["public-goods"]
        .snapshot("group-1/round-1")
        .state["game"]["total"]
        == 0
    )


def test_restart_preserves_links_renders_and_submissions(tmp_path):
    experiment = public_goods_experiment()
    run = LiveWorkflow(experiment, tmp_path / "run")
    tokens = dict(run.tokens)
    names = list(tokens)
    work = item(run, names[0])
    frozen = run.store.rendered_item(item(run, names[1])["id"])
    run.submit(names[0], work["id"], {"contribution": 5})
    run.close()
    restored = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        assert restored.tokens == tokens
        assert restored.snapshot(names[0])["items"] == []
        assert restored.store.rendered_item(item(restored, names[1])["id"]) == frozen
        restored.submit(names[0], work["id"], {"contribution": 5})
        assert (
            restored.backends["public-goods"]
            .snapshot("group-1/round-1")
            .state["game"]["total"]
            == 5
        )
    finally:
        restored.close()


def test_restart_recovers_state_commit_without_reapplying(tmp_path, monkeypatch):
    experiment = public_goods_experiment()
    run = LiveWorkflow(experiment, tmp_path / "run")
    name = next(iter(run.tokens))
    work = item(run, name)
    backend = run.backends["public-goods"]
    apply = backend.apply

    def commit_then_crash(operation):
        apply(operation)
        raise RuntimeError("lost acknowledgement")

    monkeypatch.setattr(backend, "apply", commit_then_crash)
    with pytest.raises(RuntimeError):
        run.submit(name, work["id"], {"contribution": 7})
    assert run.store.item(work["id"])["status"] == "committing"
    run.close()
    restored = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        assert restored.store.item(work["id"])["status"] == "completed"
        assert (
            restored.backends["public-goods"]
            .snapshot("group-1/round-1")
            .state["game"]["total"]
            == 7
        )
    finally:
        restored.close()


def test_group_scopes_and_barriers_are_independent(tmp_path):
    run = LiveWorkflow(
        public_goods_experiment(players=2, groups=2, rounds=1), tmp_path / "run"
    )
    try:
        for name in ("group-1-player-1", "group-1-player-2"):
            run.submit(name, item(run, name)["id"], {"contribution": 5})
        assert run.advance_automatic()
        assert (
            run.backends["public-goods"]
            .snapshot("group-1/round-1")
            .state["game"]["settled"]
        )
        assert (
            not run.backends["public-goods"]
            .snapshot("group-2/round-1")
            .state["game"]["settled"]
        )
        assert item(run, "group-2-player-1")["step"] == "group-2-contribute-1"
    finally:
        run.close()


def test_exclusive_owner_and_changed_definition(runtime):
    from filelock import Timeout

    with pytest.raises(Timeout):
        LiveWorkflow(runtime.experiment, runtime.root, resume=True)
    runtime.close()
    with pytest.raises(ValueError, match="different experiment"):
        LiveWorkflow(public_goods_experiment(rounds=3), runtime.root, resume=True)


def test_browser_requests_are_scoped_and_validated(runtime):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    client = TestClient(
        create_live_app(runtime)
    )  # explicit runtime ownership in fixture
    assert client.get("/api/state").status_code == 401
    names = list(runtime.tokens)
    assert client.get("/join/not-a-token").status_code == 401
    assert client.get("/join/" + runtime.tokens[names[0]]).status_code == 200
    state = client.get("/api/state")
    assert state.headers["cache-control"] == "no-store"
    assert "shared_state" not in state.text
    assert names[1] not in state.text
    own = state.json()["items"][0]["id"]
    foreign = item(runtime, names[1])["id"]
    headers = {"X-EDSL-Submit": "1"}
    assert (
        client.post(
            f"/api/items/{foreign}/submit",
            json={"answers": {"contribution": 4}},
            headers=headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/items/{own}/submit", json={"answers": {"contribution": 4}}
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/items/{own}/submit",
            json={"answers": {"contribution": 11}},
            headers=headers,
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/items/{own}/submit",
            json={"answers": {"contribution": 4}},
            headers=headers,
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/items/{own}/submit",
            json={"answers": {"contribution": 4}},
            headers=headers,
        ).status_code
        == 200
    )


def test_mixed_human_and_edsl_model_executor(tmp_path):
    question = QuestionNumerical(
        question_name="amount",
        question_text="Choose 0 to 10",
        min_value=0,
        max_value=10,
    )
    workflow = Workflow("Mixed performers")
    workflow.step("choose", Survey([question]))
    experiment = WorkflowExperiment(
        workflow.compile(),
        [],
        [
            Agent(name="Human", traits={"role": "human"}),
            Agent(name="AI", traits={"role": "ai"}),
        ],
        ExecutionPlan()
        .bind(role("human"), human())
        .bind(role("ai"), llm(model="test", parameters={"canned_response": "4"})),
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        assert set(run.tokens) == {"Human"}
        assert run.advance_automatic()
        assert run.store.instance_status(run.instance_id) == "running"
        run.submit("Human", item(run, "Human")["id"], {"amount": 3})
        assert run.store.instance_status(run.instance_id) == "completed"
        assert len(list((run.root / "results").glob("*.json"))) == 1
        ai_item = next(
            i for i in run.store.items(run.instance_id) if i["participant_id"] == "AI"
        )
        assert run.store.item_answers(ai_item["id"]) == {"amount": 4}
    finally:
        run.close()


def test_unsupported_browser_routing_fails_before_creating_run(tmp_path):
    experiment = public_goods_experiment()
    step = experiment.workflow.steps[0]
    survey = Survey.from_dict(step.survey.to_dict())
    survey.add_stop_rule("contribution", "contribution > 5")
    experiment.workflow = replace(
        experiment.workflow,
        steps=(replace(step, survey=survey), *experiment.workflow.steps[1:]),
    )
    with pytest.raises(ValueError, match="straight-line"):
        LiveWorkflow(experiment, tmp_path / "run")
    assert not (tmp_path / "run").exists()


def test_demo_cli_builds_a_valid_portable_experiment(tmp_path):
    from click.testing import CliRunner
    from edsl.__main__ import app

    runner = CliRunner()
    path = tmp_path / "demo.json"
    result = runner.invoke(
        app, ["orchestration", "demo", "--output", str(path), "--groups", "2"]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["status"] == "ok"
    checked = runner.invoke(app, ["orchestration", "validate", "--file", str(path)])
    assert checked.exit_code == 0, checked.output
    assert json.loads(checked.output)["data"]["participants"] == 10
    existing = path.read_bytes()
    duplicate = runner.invoke(app, ["orchestration", "demo", "--output", str(path)])
    assert duplicate.exit_code == 2
    assert path.read_bytes() == existing


def test_missing_database_is_not_recreated_on_resume(tmp_path):
    experiment = public_goods_experiment()
    run = LiveWorkflow(experiment, tmp_path / "run")
    run.close()
    database = run.root / "state-0.sqlite"
    database.rename(run.root / "state-0.backup")
    with pytest.raises(ValueError, match="Missing run database"):
        LiveWorkflow(experiment, run.root, resume=True)
    assert not database.exists()


def test_human_survey_state_operations_are_not_silently_ignored(tmp_path):
    from edsl.examples.shared_state.economic_game_ultimatum import build_survey
    from edsl.workflows.live import validate_browser_survey

    survey, _ = build_survey("test-state")
    # Remove routing to isolate the embedded state-operation incompatibility.
    from edsl import Survey

    data = survey.to_dict()
    data["rule_collection"] = Survey(list(survey.questions)).to_dict()[
        "rule_collection"
    ]
    with pytest.raises(ValueError, match="state reads and writes"):
        validate_browser_survey(Survey.from_dict(data))
