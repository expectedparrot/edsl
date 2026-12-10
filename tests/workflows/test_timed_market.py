"""Deadline defaults withdraw orders using current, attributed server observations."""

import json
import threading
import time

import pytest

from test_deadlines import clock
from test_continuous_market_template import task, state, send
from edsl.workflows.live import LiveWorkflow
from edsl.workflows.store import SQLiteWorkflowStore
from edsl.workflows.templates import load_template, route_ai_players


def ready(run):
    for i in range(1, 5):
        item = task(run, i)
        run.submit(f"group-1-player-{i}", item["id"], {"ready": "Ready"})


def create(tmp_path):
    exp = load_template("continuous-double-auction").expand(
        {"duration_seconds": 10, "action_limit": 4}
    )
    return LiveWorkflow(exp, tmp_path)


def test_expiry_cancels_resting_orders_with_automatic_observation_provenance(
    tmp_path, clock
):
    run = create(tmp_path)
    try:
        ready(run)
        before = task(run, 1)
        send(run, 3, "Post", 50)
        seller = task(run, 3)
        assert seller["deadline"] == before["deadline"]
        clock(10)
        assert task(run, 1)["step"] == "g1-r1-feedback"
        market = state(run)
        assert not market["trades"]
        assert all(order["status"] != "open" for order in market["orders"])
        assert len(run.store.rows("SELECT * FROM workflow_deadline_actions")) == 4
        recorded = SQLiteWorkflowStore.read_recorded_item(
            run.root / "workflow.sqlite",
            "experiment",
            "g1-r1-player-1-action-1",
            "group-1-player-1",
        )
        assert recorded["response_source"] == "timeout"
        assert recorded["answers"] == {"action": "Finish", "price": 0}
        assert recorded["observation"]["id"] != before["observation"]["id"]
        with pytest.raises(ValueError, match="different content"):
            send(run, 1, "Post", 60, before)
        assert not state(run)["trades"]
    finally:
        run.close()


def test_trade_before_expiry_keeps_accounts_and_payoffs(tmp_path, clock):
    run = create(tmp_path)
    try:
        ready(run)
        send(run, 3, "Post", 40)
        send(run, 1, "Post", 50)
        before = state(run)
        assert len(before["trades"]) == 1
        clock(10)
        text = task(run, 1)["questions"][0]["question_text"]
        assert "60" in text
        after = state(run)
        assert after["trades"] == before["trades"]
        assert after["accounts"] == before["accounts"]
        assert sum(a["cash"] for a in after["accounts"].values()) == 400
        assert sum(a["inventory"] for a in after["accounts"].values()) == 4
    finally:
        run.close()


def test_expiry_order_withdrawal_recovers_after_lost_ack(tmp_path, clock, monkeypatch):
    run = create(tmp_path)
    exp = run.experiment
    ready(run)
    send(run, 3, "Post", 40)
    apply = run.backends["continuous-market-g1-r1"].apply

    def lose_ack(operation):
        apply(operation)
        raise RuntimeError("lost close acknowledgement")

    monkeypatch.setattr(run.backends["continuous-market-g1-r1"], "apply", lose_ack)
    clock(10)
    with pytest.raises(RuntimeError, match="lost close"):
        run.coordinator.advance_time(run.instance_id)
    run.close()
    run = LiveWorkflow(exp, tmp_path, resume=True)
    try:
        assert task(run, 1)["step"] == "g1-r1-feedback"
        assert not state(run)["trades"]
        assert all(o["status"] != "open" for o in state(run)["orders"])
        assert len(run.store.rows("SELECT * FROM workflow_deadline_actions")) == 4
    finally:
        run.close()


def test_late_model_cannot_cross_an_order_after_market_closes(
    tmp_path, clock, monkeypatch
):
    from edsl.jobs import Jobs

    entered, release = threading.Event(), threading.Event()
    original = Jobs.run

    def blocked(self, *args, **kwargs):
        entered.set()
        assert release.wait(15)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Jobs, "run", blocked)
    exp = route_ai_players(
        load_template("continuous-double-auction").expand(
            {"duration_seconds": 10, "action_limit": 3}
        ),
        count=1,
        model="test",
        service="test",
        parameters={"canned_response": {"action": "Post", "price": 40}},
    )
    run = LiveWorkflow(exp, tmp_path)
    ready(run)
    run.start()
    try:
        assert entered.wait(5)
        send(run, 1, "Post", 50)
        assert len(state(run)["orders"]) == 1
        clock(10)
        until = time.monotonic() + 10
        while (
            len(run.store.rows("SELECT * FROM workflow_deadline_actions")) < 4
            and time.monotonic() < until
        ):
            time.sleep(0.02)
        assert len(run.store.rows("SELECT * FROM workflow_deadline_actions")) == 4
        run.stop.set()
        release.set()
        run.worker.join(10)
        assert not run.worker.is_alive()
        assert not state(run)["trades"]
        assert len(state(run)["orders"]) == 1
        saved = SQLiteWorkflowStore.read_recorded_item(
            run.root / "workflow.sqlite",
            "experiment",
            "g1-r1-player-4-action-1",
            "group-1-player-4",
        )
        assert saved["response_source"] == "timeout"
        assert saved["answers"]["action"] == "Finish"
    finally:
        release.set()
        run.close()
