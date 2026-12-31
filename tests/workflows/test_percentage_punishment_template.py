"""Percentage caps precede sending costs; incoming sanctions remain unattributed."""

from copy import deepcopy
import json

import pytest

from edsl.workflows.live import LiveWorkflow
from edsl.workflows.templates import load_template, route_ai_players


def task(run, i):
    return run.snapshot(f"group-1-player-{i}")["items"][0]


def send(run, i, answers):
    item = task(run, i)
    run.submit(f"group-1-player-{i}", item["id"], answers)
    return item


def zeros(i):
    return {f"Player {j}": 0 for j in range(1, 5) if j != i}


def test_full_sanctions_cap_income_but_do_not_erase_sending_costs(tmp_path):
    run = LiveWorkflow(
        load_template("percentage-punishment").expand(), tmp_path / "run"
    )
    try:
        for i in range(1, 5):
            send(run, i, {"contribution": 0})
        fourth = deepcopy(task(run, 4))
        for i in range(1, 5):
            send(run, i, {"points": {s: 10 for s in zeros(i)}})
            if i < 4:
                assert task(run, 4) == fourth
        state = (
            run.backends["percentage-punishment-g1-r1"]
            .snapshot("group-1/round-1")
            .state["ledger"]
        )
        for i in range(1, 5):
            account = state["accounts"][f"Player {i}"]
            assert account == {
                "base": 20,
                "received": 30,
                "cost": 90,
                "retained": 0,
                "payoff": -90,
            }
            view = run.store.rendered_item(task(run, i)["id"])["shared_state"]["ledger"]
            assert view["your_account"] == account
            assert "points" not in view and "accounts" not in view
    finally:
        run.close()


def test_last_punishment_recovers_without_double_deduction(tmp_path, monkeypatch):
    experiment = load_template("percentage-punishment").expand()
    run = LiveWorkflow(experiment, tmp_path / "run")
    for i in range(1, 5):
        send(run, i, {"contribution": 20})
    for i in [1, 2, 3]:
        send(run, i, {"points": zeros(i)})
    item = task(run, 4)
    backend = run.backends["percentage-punishment-g1-r1"]
    apply = backend.apply

    def lose_ack(operation):
        apply(operation)
        raise RuntimeError("lost sanction acknowledgement")

    monkeypatch.setattr(backend, "apply", lose_ack)
    answers = {"points": {**zeros(4), "Player 1": 3}}
    try:
        with pytest.raises(RuntimeError, match="lost sanction"):
            send(run, 4, answers)
        saved = deepcopy(backend.snapshot("group-1/round-1").state)
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        run.submit("group-1-player-4", item["id"], answers)
        assert (
            run.backends["percentage-punishment-g1-r1"]
            .snapshot("group-1/round-1")
            .state
            == saved
        )
        assert task(run, 4)["step"] == "g1-r1-feedback"
    finally:
        run.close()


def test_model_sees_contributions_and_cost_schedule_without_incoming_points(tmp_path):
    response = {"Player 1": 2, "Player 2": 0, "Player 3": 0}
    experiment = route_ai_players(
        load_template("percentage-punishment").expand(),
        count=1,
        model="test",
        service="test",
        parameters={
            "canned_response": {
                "contribution": "20",
                "points": json.dumps(response),
                "acknowledge": "Continue",
            }
        },
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        for i in [1, 2, 3]:
            send(run, i, {"contribution": 0 if i == 1 else 20})
        assert run.advance_automatic()
        item = run.store.items(run.instance_id, step_name="g1-r1-punish-4")[0]
        for i in [1, 2, 3]:
            send(run, i, {"points": {**zeros(i), "Player 4": 1}})
        assert run.advance_automatic()
        result = next((tmp_path / "run/results").glob(item["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        assert (
            "Player 1 contributed 0" in prompt
            and "3: 4;" in prompt
            and "10: 30;" in prompt
        )
        assert "Points received:" not in prompt
        assert run.store.item_answers(item["id"]) == {"points": response}
        assert run.advance_automatic()
    finally:
        run.close()


@pytest.mark.parametrize(
    "parameters",
    [
        {"cost_table": [1] * 11},
        {"cost_table": [0, 2, 1] + [3] * 8},
        {"marginal_return": 0.25},
    ],
)
def test_incoherent_punishment_parameters_fail_before_launch(parameters):
    with pytest.raises(ValueError):
        load_template("percentage-punishment").expand(parameters)
