"""Recorded live information updates independently of stable decision forms."""

from copy import deepcopy
import json

import pytest

from edsl import Agent, QuestionNumerical, QuestionMultipleChoice, Survey
from edsl.sharedstate import (
    Machine,
    Command,
    SharedState,
    SharedStateMap,
    StateType as T,
    state_field as sf,
    field as F,
    arg as A,
    current_value,
    assign,
)
from edsl.workflows import Workflow, WorkflowExperiment, ExecutionPlan, human, role
from edsl.workflows.definition import ParticipantHistory
from edsl.workflows.live import LiveWorkflow
from edsl.workflows.store import SQLiteWorkflowStore
from edsl.workflows.templates import route_ai_players

CONFIG = {
    "version": 1,
    "targets": ["ledger"],
    "title": "Current information",
    "text": "Public total: {{ shared_state.ledger.total }}. Your private value: {{ shared_state.ledger.private }}. Message: {{ shared_state.ledger.message }}",
    "submission_policy": "latest_state",
}


def observation_experiment(config=None):
    machine = Machine(
        "Observation test",
        constants={},
        fields={
            "total": sf(T.number(), 0),
            "private": sf(T.map(), {"a": 17, "b": 23}),
            "moves": sf(T.map(), {}),
        },
        commands={
            "move": Command(
                {"amount": T.number(minimum=0, maximum=10)},
                (
                    assign("total", F("total") + A("amount")),
                    assign(
                        "private",
                        F("private").with_item(
                            current_value("name"),
                            F("private").get(current_value("name")) + 1,
                        ),
                    ),
                    assign(
                        "moves",
                        F("moves").with_item(current_value("name"), A("amount")),
                    ),
                ),
            )
        },
        view={
            "total": F("total"),
            "private": F("private").get(current_value("name")),
            "message": "{{ 2 + 2 }} <script>unsafe()</script>",
        },
    )
    state = SharedStateMap(SharedState(ledger=machine), state_id="observations")
    ledger = state.by("market").ledger
    workflow = Workflow("Live information")
    question = QuestionNumerical(
        question_name="amount",
        question_text="Choose an amount from 0 to 10.",
        min_value=0,
        max_value=10,
    )
    move = workflow.step(
        "move",
        Survey([question]),
        assigned_to=role("player"),
        visible_to=role("experimenter"),
        reads=[ledger.read()],
        writes=[ledger.command("move", amount=question.answer)],
        metadata={"live_observation": deepcopy(CONFIG if config is None else config)},
    )
    workflow.step(
        "recall",
        Survey(
            [
                QuestionMultipleChoice(
                    question_name="ack",
                    question_text="Continue.",
                    question_options=["Continue"],
                )
            ]
        ),
        assigned_to=role("player"),
        after=move,
        participant_history=[ParticipantHistory("move", ("amount",))],
    )
    return WorkflowExperiment(
        workflow.compile(),
        [state],
        [Agent(name=n, traits={"role": "player", "group": "one"}) for n in ["a", "b"]],
        ExecutionPlan().bind(role("player"), human()),
    )


def task(run, name):
    return run.snapshot(name)["items"][0]


def submit(run, name, item, amount):
    return run.submit(
        name, item["id"], {"amount": amount}, observation_id=item["observation"]["id"]
    )


def test_observations_refresh_without_changing_form_and_keep_accepted_history(tmp_path):
    run = LiveWorkflow(observation_experiment(), tmp_path / "run")
    try:
        a, b = task(run, "a"), task(run, "b")
        original = deepcopy(run.store.rendered_item(b["id"]))
        assert "Your private value: 23" in b["observation"]["text"]
        assert "17" not in b["observation"]["text"]
        assert "{{ 2 + 2 }} <script>unsafe()</script>" in b["observation"]["text"]
        assert set(b["observation"]) == {"id", "title", "text"}
        submit(run, "a", a, 7)
        updated = task(run, "b")
        assert updated["questions"] == b["questions"]
        assert updated["observation"]["id"] != b["observation"]["id"]
        assert "Public total: 7" in updated["observation"]["text"]
        assert run.store.rendered_item(b["id"]) == original
        # A limit-style action may have been decided using an earlier display.
        submit(run, "b", b, 2)
        accepted = run.store.submission_observation(b["id"])
        assert accepted["id"] == b["observation"]["id"]
        assert accepted["shared_state"]["ledger"]["total"] == 0
        assert (
            run.backends["observations"].snapshot("market").state["ledger"]["total"]
            == 9
        )
        recall = task(run, "b")["questions"][0]["question_text"]
        assert "Public total: 0" in recall and "Public total: 7" not in recall
        assert recall.count("Current information") == 1
        recorded = SQLiteWorkflowStore.read_recorded_item(
            tmp_path / "run/workflow.sqlite", "experiment", "move", "b"
        )
        assert recorded["observation"] == b["observation"]
        from click.testing import CliRunner
        from edsl.__main__ import app

        checked = CliRunner().invoke(
            app,
            [
                "orchestration",
                "check-item",
                str(tmp_path / "run"),
                "--step",
                "move",
                "--participant",
                "b",
                "--expect-observation-text",
                "Public total: 0",
                "--forbid-observation-text",
                "Your private value: 17",
            ],
        )
        assert checked.exit_code == 0, checked.output
        assert json.loads(checked.output)["data"]["observation"] == b["observation"]
        submit(run, "b", b, 2)
        with pytest.raises(ValueError, match="different content"):
            submit(run, "b", updated, 2)
    finally:
        run.close()


def test_hidden_state_change_does_not_change_visible_observation_id(tmp_path):
    run = LiveWorkflow(observation_experiment(), tmp_path / "run")
    try:
        a, b = task(run, "a"), task(run, "b")
        submit(
            run, "a", a, 0
        )  # Changes only a's private value and private move record.
        assert task(run, "b")["observation"] == b["observation"]
        assert (
            len(
                run.store.rows(
                    "SELECT * FROM workflow_live_observations WHERE work_item_id=?",
                    (b["id"],),
                )
            )
            == 1
        )
    finally:
        run.close()


def test_missing_foreign_unknown_observations_fail_before_intent(tmp_path):
    run = LiveWorkflow(observation_experiment(), tmp_path / "run")
    try:
        a, b = task(run, "a"), task(run, "b")
        for identifier in [None, "missing", b["observation"]["id"]]:
            with pytest.raises(ValueError, match="observation"):
                run.submit("a", a["id"], {"amount": 2}, observation_id=identifier)
            assert run.store.submission_intent(a["id"]) is None
            assert run.store.submission_observation(a["id"]) is None
        with pytest.raises(ValueError):
            submit(run, "a", a, 12)
        assert run.store.submission_intent(a["id"]) is None
    finally:
        run.close()


def test_observation_survives_committed_effect_lost_acknowledgement(
    tmp_path, monkeypatch
):
    experiment = observation_experiment()
    run = LiveWorkflow(experiment, tmp_path / "run")
    a = task(run, "a")
    backend = run.backends["observations"]
    apply = backend.apply

    def lose_ack(operation):
        apply(operation)
        raise RuntimeError("lost acknowledgement")

    monkeypatch.setattr(backend, "apply", lose_ack)
    try:
        with pytest.raises(RuntimeError, match="lost acknowledgement"):
            submit(run, "a", a, 4)
        assert run.store.submission_observation(a["id"])["id"] == a["observation"]["id"]
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        submit(run, "a", a, 4)
        assert (
            run.backends["observations"].snapshot("market").state["ledger"]["total"]
            == 4
        )
        assert run.store.submission_observation(a["id"])["id"] == a["observation"]["id"]
    finally:
        run.close()


def test_model_gets_latest_panel_and_keeps_its_actual_observation(tmp_path):
    experiment = route_ai_players(
        observation_experiment(),
        count=1,
        model="test",
        service="test",
        parameters={"canned_response": {"amount": 2, "ack": "Continue"}},
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        a = task(run, "a")
        submit(run, "a", a, 7)
        item = next(
            i
            for i in run.store.items(run.instance_id, step_name="move")
            if i["participant_id"] == "b"
        )
        assert run.advance_automatic()
        result = next((tmp_path / "run/results").glob(item["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        assert "Public total: 7" in prompt and "Your private value: 23" in prompt
        assert "{{ 2 + 2 }}" in prompt
        assert "Your private value: 17" not in prompt
        assert run.store.submission_observation(item["id"])["display"][
            "text"
        ].startswith("Public total: 7")
    finally:
        run.close()


@pytest.mark.parametrize(
    "patch",
    [
        {"version": True},
        {"targets": []},
        {"targets": ["missing"]},
        {"targets": ["ledger", "ledger"]},
        {"submission_policy": "unknown"},
        {"text": "{{ workflow.answers }}"},
        {"extra": 1},
    ],
)
def test_observation_contract_rejects_invalid_data(patch):
    with pytest.raises(ValueError, match="live_observation"):
        observation_experiment({**CONFIG, **patch})


def test_batch_cannot_silently_drop_observation_requirements(tmp_path):
    with pytest.raises(ValueError, match="LiveWorkflow"):
        observation_experiment().run(tmp_path / "batch")
    assert not (tmp_path / "batch").exists()


def test_frozen_survey_cannot_reference_changing_shared_state():
    raw = observation_experiment().to_dict()
    raw["workflow"]["steps"][0]["survey"]["questions"][0][
        "question_text"
    ] = "{{ shared_state.ledger.total }}"
    with pytest.raises(ValueError, match="frozen survey"):
        WorkflowExperiment.from_dict(raw)


def test_other_delivery_paths_fail_before_external_calls(tmp_path):
    from edsl.workflows.delivery import HumanizeDeliveryAdapter, DeliveryRequest
    from edsl.workflows.simulation import WorkflowSimulation

    class UnusedProvider:
        def __getattr__(self, name):
            raise AssertionError("External provider must not be called")

    run = LiveWorkflow(observation_experiment(), tmp_path / "run")
    try:
        item = task(run, "a")
        adapter = HumanizeDeliveryAdapter(run.coordinator, UnusedProvider())
        with pytest.raises(ValueError, match="LiveWorkflow"):
            adapter.deliver(
                DeliveryRequest("test", run.instance_id, item["id"], "move", "a")
            )
        simulation = WorkflowSimulation(run.coordinator, run.agents, UnusedProvider())
        with pytest.raises(ValueError, match="LiveWorkflow"):
            simulation.run(run.instance_id)
        assert run.store.attempts(item["id"]) == []
    finally:
        run.close()


def test_refresh_reuses_pinned_definition(tmp_path, monkeypatch):
    run = LiveWorkflow(observation_experiment(), tmp_path)
    try:
        item = task(run, "a")
        monkeypatch.setattr(
            type(run.coordinator.workflow),
            "to_dict",
            lambda self: pytest.fail("refresh serialized the whole workflow"),
        )
        assert task(run, "a")["observation"] == item["observation"]
    finally:
        run.close()
