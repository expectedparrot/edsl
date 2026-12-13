"""Exact ticket incentives, hidden draws, and durable fixed-prize settlement."""

from copy import deepcopy
import json

import pytest

from edsl.sharedstate.dsl_runtime import Runtime
from edsl.workflows.live import LiveWorkflow
from edsl.workflows.templates import load_template, route_ai_players


def test_native_ticket_counts_make_truthful_grid_reports_optimal():
    runtime = Runtime()
    scores = {}
    for event in [0, 1]:
        experiment = load_template("binarized-belief").expand(
            {"prior_percent": 100 * event}
        )
        machine = experiment.states[0].definition.machines["ledger"]
        initial = runtime.initial_state(machine)
        assert initial["event"] == bool(event)
        scores[event] = []
        for report in range(101):
            state = runtime.execute(
                machine,
                initial,
                "report",
                {"probabilities": {"Red": report, "Blue": 100 - report}},
                current={"role": "player"},
            ).state
            assert 0 <= state["winning_tickets"] <= 10000
            assert state["payoff"] in {0, 100}
            scores[event].append(state["winning_tickets"])
    for belief in range(101):
        # Compare native payouts over all reports, including both boundaries.
        expected = [
            belief * scores[1][report] + (100 - belief) * scores[0][report]
            for report in range(101)
        ]
        assert [i for i, value in enumerate(expected) if value == max(expected)] == [
            belief
        ]


def test_payment_draw_remains_private_and_recovers_without_reroll(
    tmp_path, monkeypatch
):
    experiment = load_template("binarized-belief").expand({"groups": 2})
    run = LiveWorkflow(experiment, tmp_path / "run")
    item = run.snapshot("group-1-player")["items"][0]
    peer = deepcopy(run.snapshot("group-2-player")["items"][0])
    view = run.store.rendered_item(item["id"])["shared_state"]["ledger"]
    assert all(
        view[key] is None
        for key in [
            "event",
            "winning_tickets",
            "ticket",
            "won",
            "payoff",
            "benchmark_percent",
        ]
    )
    backend = run.backends["binarized-g1-r1"]
    apply = backend.apply

    def lose_ack(operation):
        apply(operation)
        raise RuntimeError("lost lottery acknowledgement")

    monkeypatch.setattr(backend, "apply", lose_ack)
    answers = {"probabilities": {"Red": 50, "Blue": 50}}
    try:
        with pytest.raises(RuntimeError, match="lost lottery"):
            run.submit("group-1-player", item["id"], answers)
        saved = deepcopy(backend.snapshot("group-1/round-1").state)
        assert saved["ledger"]["closed"]
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        run.submit("group-1-player", item["id"], answers)
        assert (
            run.backends["binarized-g1-r1"].snapshot("group-1/round-1").state == saved
        )
        assert run.snapshot("group-2-player")["items"][0] == peer
        assert run.snapshot("group-1-player")["items"][0]["step"] == "g1-r1-feedback"
    finally:
        run.close()


def test_model_gets_signal_and_fixed_prize_rule_without_hidden_ticket(tmp_path):
    experiment = route_ai_players(
        load_template("binarized-belief").expand(),
        count=1,
        model="test",
        service="test",
        parameters={
            "canned_response": {
                "probabilities": json.dumps({"Red": 75, "Blue": 25}),
                "acknowledge": "Continue",
            }
        },
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        decision = run.store.items(run.instance_id, step_name="g1-r1-report")[0]
        assert run.advance_automatic()
        result = next((tmp_path / "run/results").glob(decision["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        assert (
            "Your private signal is" in prompt and "fixed prize of 100 tokens" in prompt
        )
        assert "Payment ticket:" not in prompt and "binarized-demo" not in prompt
        assert run.store.item_answers(decision["id"]) == {
            "probabilities": {"Red": 75, "Blue": 25}
        }
        assert run.advance_automatic()
        assert run.snapshot("group-1-player")["status"] == "completed"
    finally:
        run.close()
