"""Resale, private portfolios and exactly-once timed dividend settlement."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json

import pytest

from test_deadlines import clock
from edsl.workflows.live import LiveWorkflow
from edsl.workflows.templates import load_template, route_ai_players


def person(i, group=1):
    return f"group-{group}-trader-{i}"


def task(run, i, group=1):
    return run.snapshot(person(i, group))["items"][0]


def send(run, i, answers, group=1):
    item = task(run, i, group)
    kwargs = (
        {"observation_id": item["observation"]["id"]} if "observation" in item else {}
    )
    run.submit(person(i, group), item["id"], answers, **kwargs)
    return item


def state(run, group=1):
    return (
        run.backends[f"continuous-asset-g{group}"]
        .snapshot(f"group-{group}")
        .state["ledger"]["market"]
    )


def ready(run, group=1):
    for i in range(1, 5):
        send(run, i, {"ready": "Ready"}, group)


def act(run, i, action, price=0, group=1):
    return send(run, i, {"action": action, "price": price}, group)


def experiment(**parameters):
    return load_template("continuous-asset-market").expand(
        {
            "rounds": 2,
            "action_limit": 4,
            "period_seconds": 10,
            "dividends": [10],
            **parameters,
        }
    )


def test_expiry_pays_current_holdings_and_new_period_has_fresh_clock(tmp_path, clock):
    run = LiveWorkflow(experiment(), tmp_path)
    try:
        ready(run)
        act(run, 2, "Sell", 40)
        act(run, 1, "Buy", 50)
        act(run, 1, "Sell", 70)
        act(run, 3, "Buy", 80)
        act(run, 4, "Buy", 20)
        deadline = task(run, 4)["deadline"]["due_at"]
        assert state(run)["accounts"]["Trader 1"]["cash"] == 130
        clock(10)
        assert task(run, 1)["step"] == "g1-r1-feedback"
        first = deepcopy(state(run))
        assert first["closed"] and len(first["history"]) == 1
        assert first["history"][0]["trade_prices"] == [40, 70]
        assert first["accounts"]["Trader 3"] == {
            "cash": 50,
            "inventory": 2,
            "dividends_received": 20,
        }
        assert sum(a["cash"] for a in first["accounts"].values()) == 440
        assert all(o["status"] != "open" for o in first["orders"])
        clock(100)
        for i in range(1, 5):
            send(run, i, {"acknowledge": "Continue"})
        ready(run)
        assert task(run, 4)["deadline"]["due_at"] > deadline
        assert state(run)["accounts"] == first["accounts"]
        assert state(run)["history"] == first["history"]
        act(run, 3, "Sell", 25)
        act(run, 2, "Buy", 30)
        clock(10)
        text = task(run, 2)["questions"][0]["question_text"]
        assert "The asset has expired" in text
        last = state(run)
        assert len(last["history"]) == 2
        assert sum(a["cash"] for a in last["accounts"].values()) == 480
        assert sum(a["inventory"] for a in last["accounts"].values()) == 4
        for i in range(1, 5):
            send(run, i, {"acknowledge": "Continue"})
        assert run.store.instance_status(run.instance_id) == "completed"
    finally:
        run.close()


def test_lost_timeout_dividend_ack_recovers_without_repaying(
    tmp_path, clock, monkeypatch
):
    exp = experiment(rounds=1)
    run = LiveWorkflow(exp, tmp_path)
    ready(run)
    act(run, 2, "Sell", 40)
    act(run, 1, "Buy", 50)
    for i in [1, 2, 3]:
        act(run, i, "Finish")
    apply = run.backends["continuous-asset-g1"].apply

    def lose_ack(operation):
        result = apply(operation)
        if state(run)["closed"]:
            raise RuntimeError("lost dividend acknowledgement")
        return result

    monkeypatch.setattr(run.backends["continuous-asset-g1"], "apply", lose_ack)
    clock(10)
    try:
        with pytest.raises(RuntimeError, match="lost dividend"):
            run.coordinator.advance_time(run.instance_id)
        saved = deepcopy(state(run))
        assert saved["accounts"]["Trader 1"]["dividends_received"] == 20
    finally:
        run.close()
    run = LiveWorkflow(exp, tmp_path, resume=True)
    try:
        assert task(run, 4)["step"] == "g1-r1-feedback"
        run.coordinator.advance_time(run.instance_id)
        assert state(run) == saved
        assert len(saved["history"]) == 1
    finally:
        run.close()


def test_simultaneous_buyers_cannot_duplicate_inventory_and_groups_are_isolated(
    tmp_path, clock
):
    run = LiveWorkflow(experiment(groups=2, rounds=1), tmp_path)
    try:
        ready(run)
        ready(run, 2)
        before = deepcopy(task(run, 1, 2))
        act(run, 2, "Sell", 40)
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda i: act(run, i, "Buy", 50), [1, 3]))
        assert task(run, 1, 2) == before
        market = state(run)
        assert len(market["trades"]) == 1
        assert sum(a["cash"] for a in market["accounts"].values()) == 400
        assert sum(a["inventory"] for a in market["accounts"].values()) == 4
        assert all(
            a["inventory"] >= 0 and a["cash"] >= 0 for a in market["accounts"].values()
        )
        clock(10)
        task(run, 1)
        assert len(state(run)["history"]) == len(state(run, 2)["history"]) == 1
        assert state(run, 2)["trades"] == []
    finally:
        run.close()


def test_model_observes_public_quotes_but_not_other_accounts_or_future_draws(
    tmp_path, clock
):
    exp = route_ai_players(
        experiment(
            rounds=1, initial_cash=[911, 901, 891, 843], seed="private-asset-seed"
        ),
        count=1,
        model="test",
        service="test",
        parameters={"canned_response": {"action": "Buy", "price": 50}},
    )
    run = LiveWorkflow(exp, tmp_path)
    try:
        ready(run)
        act(run, 2, "Sell", 40)
        item = task(run, 4)
        view = run.coordinator.observe(item["id"])["shared_state"]["ledger"]
        assert not {"accounts", "market", "seed"}.intersection(view)
        assert view["last_dividend"] is None and view["history"] == []
        assert run.advance_automatic()
        result = next((tmp_path / "results").glob(item["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        assert "O1 at 40" in prompt and "Your cash: 843" in prompt
        assert all(
            value not in prompt for value in ["911", "901", "891", "private-asset-seed"]
        )
        assert state(run)["accounts"]["Trader 4"]["inventory"] == 2
    finally:
        run.close()
