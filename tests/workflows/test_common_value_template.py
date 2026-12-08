"""Common values and correlated signals stay behind participant-specific views."""

from copy import deepcopy
import json

import pytest

from edsl.workflows.live import LiveWorkflow
from edsl.workflows.templates import load_template, route_ai_players


def task(run, name):
    return run.snapshot(name)["items"][0]


def submit(run, name, answer):
    item = task(run, name)
    run.submit(name, item["id"], answer)
    return item


def test_signal_views_and_sealed_bids_are_isolated_across_groups(tmp_path):
    experiment = load_template("common-value-auction").expand({"groups": 2})
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        items = {a.name: deepcopy(task(run, a.name)) for a in experiment.agents}
        for g in [1, 2]:
            actual = (
                run.backends[f"common-value-g{g}-r1"]
                .snapshot(f"group-{g}/round-1")
                .state["ledger"]
            )
            assert 50 <= actual["value"] <= 150
            for i in [1, 2, 3]:
                item = items[f"group-{g}-bidder-{i}"]
                view = run.store.rendered_item(item["id"])["shared_state"]["ledger"]
                assert view == {
                    "your_signal": actual["signals"][f"Bidder {i}"],
                    "value": None,
                    "winner": None,
                    "price": None,
                    "your_payoff": None,
                    "closed": False,
                }
                assert abs(view["your_signal"] - actual["value"]) <= 20
        submit(run, "group-1-bidder-1", {"bid": 150})
        assert run.snapshot("group-1-bidder-1")["items"] == []
        assert task(run, "group-1-bidder-2") == items["group-1-bidder-2"]
        assert task(run, "group-2-bidder-1") == items["group-2-bidder-1"]
        submit(run, "group-1-bidder-2", {"bid": 100})
        submit(run, "group-1-bidder-3", {"bid": 50})
        feedback = task(run, "group-1-bidder-1")
        view = run.store.rendered_item(feedback["id"])["shared_state"]["ledger"]
        assert view["closed"] and view["price"] == 150
        assert view["your_payoff"] == view["value"] - 150
        assert "signals" not in view and "bids" not in view and "payoffs" not in view
        assert task(run, "group-2-bidder-1") == items["group-2-bidder-1"]
    finally:
        run.close()


def test_common_value_settlement_recovers_after_lost_ack(tmp_path, monkeypatch):
    experiment = load_template("common-value-auction").expand(
        {"payment_rule": "second_price"}
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    submit(run, "group-1-bidder-1", {"bid": 100})
    submit(run, "group-1-bidder-2", {"bid": 80})
    final = task(run, "group-1-bidder-3")
    backend = run.backends["common-value-g1-r1"]
    apply = backend.apply

    def lose_ack(operation):
        apply(operation)
        raise RuntimeError("lost auction acknowledgement")

    monkeypatch.setattr(backend, "apply", lose_ack)
    try:
        with pytest.raises(RuntimeError, match="lost auction"):
            run.submit("group-1-bidder-3", final["id"], {"bid": 90})
        saved = deepcopy(backend.snapshot("group-1/round-1").state)
        assert saved["ledger"]["winner"] == "Bidder 1"
        assert saved["ledger"]["price"] == 90
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        run.submit("group-1-bidder-3", final["id"], {"bid": 90})
        assert (
            run.backends["common-value-g1-r1"].snapshot("group-1/round-1").state
            == saved
        )
        assert task(run, "group-1-bidder-3")["step"] == "g1-r1-feedback"
    finally:
        run.close()


def test_common_value_model_gets_private_signal_and_payment_rule(tmp_path):
    experiment = route_ai_players(
        load_template("common-value-auction").expand(),
        count=1,
        model="test",
        service="test",
        parameters={"canned_response": {"bid": 75, "acknowledge": "Continue"}},
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        submit(run, "group-1-bidder-1", {"bid": 20})
        submit(run, "group-1-bidder-2", {"bid": 40})
        decision = next(
            i
            for i in run.store.items(run.instance_id, step_name="g1-r1-bid")
            if i["participant_id"] == "group-1-bidder-3"
        )
        actual = (
            run.backends["common-value-g1-r1"]
            .snapshot("group-1/round-1")
            .state["ledger"]
        )
        assert run.advance_automatic()
        result = next((tmp_path / "run/results").glob(decision["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        assert f'Your private signal: {actual["signals"]["Bidder 3"]}.' in prompt
        assert "The winner pays their own bid" in prompt
        assert "Actual value:" not in prompt and "Winner:" not in prompt
        assert run.store.item_answers(decision["id"]) == {"bid": 75}
        assert run.advance_automatic()
    finally:
        run.close()
