"""Market information boundaries, conservation, and durable transfers."""

from copy import deepcopy
import json

import pytest

from edsl.workflows.live import LiveWorkflow
from edsl.workflows.templates import load_template, route_ai_players


def task(run, participant):
    return run.snapshot(participant)["items"][0]


def submit(run, participant, answer):
    item = task(run, participant)
    run.submit(participant, item["id"], answer)
    return item


def post_prices(run, prices=(30, 40)):
    for i, price in enumerate(prices, 1):
        submit(run, f"group-1-seller-{i}", {"price": price})


def ledger(run):
    return (
        run.backends["posted-offer-g1-r1"].snapshot("group-1/round-1").state["ledger"]
    )


def test_posted_offers_seal_prices_and_conserve_inventory_and_tokens(tmp_path):
    experiment = load_template("posted-offer").expand()
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        second = task(run, "group-1-seller-2")
        frozen = deepcopy(run.store.rendered_item(second["id"]))
        assert frozen["shared_state"]["ledger"]["prices"] == {}
        submit(run, "group-1-seller-1", {"price": 30})
        assert run.store.rendered_item(second["id"]) == frozen
        assert run.snapshot("group-1-buyer-1")["items"] == []
        submit(run, "group-1-seller-2", {"price": 40})
        for i, selected in enumerate(["Seller 1", "Seller 1", "Seller 2", "Pass"], 1):
            name = f"group-1-buyer-{i}"
            item = task(run, name)
            view = run.store.rendered_item(item["id"])["shared_state"]["ledger"]
            assert not {"costs", "values", "purchases", "payoffs"}.intersection(view)
            assert view["your_payoff"] is None
            options = item["questions"][0]["question_options"]
            assert options == (
                ["Seller 1", "Seller 2", "Pass"] if i <= 2 else ["Seller 2", "Pass"]
            )
            if i == 3:
                before = deepcopy(ledger(run))
                with pytest.raises(ValueError):
                    run.submit(name, item["id"], {"seller": "Seller 1"})
                assert run.store.submission_intent(item["id"]) is None
                assert ledger(run) == before
            run.submit(name, item["id"], {"seller": selected})
        state = ledger(run)
        assert state["stock"] == {"Seller 1": 0, "Seller 2": 1}
        assert sum(state["sales"].values()) + sum(state["stock"].values()) == 4
        assert sum(state["payments"].values()) == sum(state["revenue"].values()) == 100
        assert sum(state["cash"].values()) == 400 - 100
        # Total surplus = purchased values (80+70+60) - production costs (10+10+20).
        assert sum(state["payoffs"].values()) == 170
        assert state["closed"]
    finally:
        run.close()


def test_purchase_recovery_transfers_inventory_and_cash_exactly_once(
    tmp_path, monkeypatch
):
    experiment = load_template("posted-offer").expand()
    run = LiveWorkflow(experiment, tmp_path / "run")
    post_prices(run)
    first = task(run, "group-1-buyer-1")
    backend = run.backends["posted-offer-g1-r1"]
    apply = backend.apply

    def lose_ack(operation):
        apply(operation)
        raise RuntimeError("lost acknowledgement")

    monkeypatch.setattr(backend, "apply", lose_ack)
    try:
        with pytest.raises(RuntimeError, match="lost acknowledgement"):
            run.submit("group-1-buyer-1", first["id"], {"seller": "Seller 1"})
        committed = deepcopy(ledger(run))
        assert committed["stock"]["Seller 1"] == 1
        assert committed["cash"]["Buyer 1"] == 70
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        assert ledger(run) == committed
        run.submit("group-1-buyer-1", first["id"], {"seller": "Seller 1"})
        with pytest.raises(ValueError, match="different"):
            run.submit("group-1-buyer-1", first["id"], {"seller": "Seller 2"})
        assert ledger(run) == committed
        next_item = task(run, "group-1-buyer-2")
        assert (
            run.store.rendered_item(next_item["id"])["shared_state"]["ledger"]["stock"][
                "Seller 1"
            ]
            == 1
        )
    finally:
        run.close()


def test_model_buyer_receives_remaining_stock_and_own_value(tmp_path):
    experiment = route_ai_players(
        load_template("posted-offer").expand(),
        count=1,
        model="test",
        service="test",
        parameters={
            "canned_response": {"seller": "Seller 2", "acknowledge": "Continue"}
        },
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        post_prices(run)
        for i, selected in enumerate(["Seller 1", "Seller 1", "Pass"], 1):
            submit(run, f"group-1-buyer-{i}", {"seller": selected})
        item = run.store.items(run.instance_id, step_name="g1-r1-buy-4")[0]
        saved = run.store.rendered_item(item["id"])
        assert saved["shared_state"]["ledger"]["available_choices"] == [
            "Seller 2",
            "Pass",
        ]
        assert run.advance_automatic()
        result = next((tmp_path / "run/results").glob(item["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        assert "One unit is worth 50 tokens" in prompt
        assert "Seller 1: price 30, stock 0" in prompt
        assert "Seller 2: price 40, stock 2" in prompt
        assert "One unit is worth 80 tokens" not in prompt
        assert ledger(run)["payoffs"]["Buyer 4"] == 10
    finally:
        run.close()
