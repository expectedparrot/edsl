"""Independent action timing, scoped observations, and atomic market execution."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json

import pytest

from edsl.workflows.live import LiveWorkflow
from edsl.workflows.templates import load_template, route_ai_players


def task(run, position):
    return run.snapshot(f"group-1-player-{position}")["items"][0]


def state(run):
    return (
        run.backends["continuous-market-g1-r1"]
        .snapshot("group-1/round-1")
        .state["ledger"]["market"]
    )


def send(run, position, action, price=0, item=None):
    item = item or task(run, position)
    run.submit(
        f"group-1-player-{position}",
        item["id"],
        {"action": action, "price": price},
        observation_id=item["observation"]["id"],
    )
    return item


def test_one_trader_can_cancel_and_reprice_before_others_act(tmp_path):
    run = LiveWorkflow(
        load_template("continuous-double-auction").expand(), tmp_path / "run"
    )
    try:
        buyer = task(run, 1)
        frozen = deepcopy(run.store.rendered_item(buyer["id"]))
        send(run, 3, "Post", 50)
        assert task(run, 3)["step"] == "g1-r1-player-3-action-2"
        assert task(run, 1)["id"] == buyer["id"]
        assert "Open asks: O1 at 50;" in task(run, 1)["observation"]["text"]
        send(run, 3, "Cancel")
        send(run, 3, "Post", 30)
        assert "Open asks: O2 at 30;" in task(run, 1)["observation"]["text"]
        assert run.store.rendered_item(buyer["id"]) == frozen
        send(run, 1, "Post", 40)
        market = state(run)
        assert [o["status"] for o in market["orders"]] == [
            "cancelled",
            "filled",
            "filled",
        ]
        assert market["trades"][0]["price"] == 30
        assert market["accounts"]["Buyer 1"] == {"cash": 170, "inventory": 1}
        # The public panel has quotes/tape, not another trader's account or type.
        view = run.coordinator.observe(task(run, 2)["id"])["shared_state"]["ledger"]
        assert not {"accounts", "private_values", "traders", "market"}.intersection(
            view
        )
        assert view["your_cash"] == 200 and view["your_inventory"] == 0
    finally:
        run.close()


def test_two_concurrent_buyers_cannot_buy_the_same_unit_twice(tmp_path):
    run = LiveWorkflow(
        load_template("continuous-double-auction").expand(
            {"seller_inventory": 1, "action_limit": 2}
        ),
        tmp_path / "run",
    )
    try:
        send(run, 3, "Post", 40)
        items = {i: task(run, i) for i in [1, 2]}
        assert all(
            "Open asks: O1 at 40;" in item["observation"]["text"]
            for item in items.values()
        )
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda i: send(run, i, "Post", 50, items[i]), [1, 2]))
        market = deepcopy(state(run))
        assert len(market["trades"]) == 1
        assert market["accounts"]["Seller 1"] == {"cash": 40, "inventory": 0}
        assert sum(a["cash"] for a in market["accounts"].values()) == 400
        assert sum(a["inventory"] for a in market["accounts"].values()) == 2
        assert (
            sum(market["accounts"][s]["inventory"] for s in ["Buyer 1", "Buyer 2"]) == 1
        )
        for i, item in items.items():
            assert (
                run.store.submission_observation(item["id"])["id"]
                == item["observation"]["id"]
            )
            send(run, i, "Post", 50, item)
            assert state(run) == market
        assert len([o for o in market["orders"] if o["status"] == "open"]) == 1
    finally:
        run.close()


def test_lost_trade_acknowledgement_resumes_without_duplicate_fill(
    tmp_path, monkeypatch
):
    experiment = load_template("continuous-double-auction").expand({"action_limit": 2})
    run = LiveWorkflow(experiment, tmp_path / "run")
    send(run, 3, "Post", 40)
    buyer = task(run, 1)
    backend = run.backends["continuous-market-g1-r1"]
    apply = backend.apply

    def lose_ack(operation):
        apply(operation)
        raise RuntimeError("lost acknowledgement")

    monkeypatch.setattr(backend, "apply", lose_ack)
    try:
        with pytest.raises(RuntimeError, match="lost acknowledgement"):
            send(run, 1, "Post", 50, buyer)
        recorded = deepcopy(state(run))
        assert len(recorded["trades"]) == 1
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        assert state(run) == recorded
        send(run, 1, "Post", 50, buyer)
        assert state(run) == recorded
        assert task(run, 1)["step"] == "g1-r1-player-1-action-2"
        assert (
            run.store.submission_observation(buyer["id"])["id"]
            == buyer["observation"]["id"]
        )
    finally:
        run.close()


def test_model_trader_sees_fills_between_its_independent_actions(tmp_path):
    experiment = route_ai_players(
        load_template("continuous-double-auction").expand({"action_limit": 2}),
        count=1,
        model="test",
        service="test",
        parameters={
            "canned_response": {
                "action": "Post",
                "price": 40,
                "acknowledge": "Continue",
            }
        },
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        assert run.advance_automatic()  # Seller 2 posts while all humans remain ready.
        send(run, 1, "Post", 50)
        send(run, 1, "Finish")
        send(run, 2, "Finish")
        send(run, 3, "Finish")
        second = run.store.items(run.instance_id, step_name="g1-r1-player-4-action-2")[
            0
        ]
        assert run.advance_automatic()
        result = next((tmp_path / "run/results").glob(second["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        assert "Your cash: 40. Your inventory: 1." in prompt
        assert "Trade prices: [40]" in prompt
        assert "each unit sold costs you 40 tokens" in prompt
        assert "each unit sold costs you 20 tokens" not in prompt
        assert all(state(run)["done"].values())
        assert [o["status"] for o in state(run)["orders"]] == [
            "filled",
            "filled",
            "expired",
        ]
        assert task(run, 1)["step"] == "g1-r1-feedback"
    finally:
        run.close()
