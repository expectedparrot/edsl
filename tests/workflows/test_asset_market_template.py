"""Cash and asset conservation, dividend ownership, and durable period settlement."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json

import pytest

from edsl.workflows.live import LiveWorkflow
from edsl.workflows.templates import load_template, route_ai_players


def task(run, person):
    return run.snapshot(person)["items"][0]


def send(run, person, answers):
    item = task(run, person)
    run.submit(person, item["id"], answers)
    return item


def test_concurrent_groups_conserve_assets_and_cash_through_resale(tmp_path):
    run = LiveWorkflow(
        load_template("asset-market").expand(
            {"groups": 2, "rounds": 3, "dividends": [10]}
        ),
        tmp_path / "run",
    )
    try:
        people = [a.name for a in run.experiment.agents]
        for period in range(1, 4):
            quotes = (
                [("Buy", 60), ("Sell", 20), ("Pass", 0), ("Pass", 0)]
                if period % 2
                else [("Sell", 50), ("Buy", 70), ("Pass", 0), ("Pass", 0)]
            )
            items = {person: deepcopy(task(run, person)) for person in people}
            send(run, "group-1-trader-1", dict(zip(["side", "price"], quotes[0])))
            assert task(run, "group-1-trader-4") == items["group-1-trader-4"]
            with ThreadPoolExecutor(max_workers=7) as pool:
                list(
                    pool.map(
                        lambda person: run.submit(
                            person,
                            items[person]["id"],
                            dict(zip(["side", "price"], quotes[int(person[-1]) - 1])),
                        ),
                        people[1:],
                    )
                )
            for g in [1, 2]:
                market = (
                    run.backends[f"asset-g{g}"]
                    .snapshot(f"group-{g}")
                    .state["ledger"]["market"]
                )
                assert market["period"] == period + 1
                assert sum(a["units"] for a in market["accounts"].values()) == 4
                assert (
                    sum(a["cash"] for a in market["accounts"].values())
                    == 400 + 40 * period
                )
                assert (
                    sum(a["dividends_received"] for a in market["accounts"].values())
                    == 40 * period
                )
                assert all(
                    a["cash"] >= 0 and a["units"] >= 0
                    for a in market["accounts"].values()
                )
                assert market["last"]["volume"] == 1
            for person in people:
                send(run, person, {"acknowledge": "Continue"})
        assert run.store.instance_status(run.instance_id) == "completed"
    finally:
        run.close()


def test_lost_settlement_ack_cannot_repeat_trade_or_dividend(tmp_path, monkeypatch):
    experiment = load_template("asset-market").expand({"rounds": 2, "dividends": [10]})
    run = LiveWorkflow(experiment, tmp_path / "run")
    for i, quote in enumerate([("Buy", 60), ("Sell", 20), ("Pass", 0)], 1):
        send(run, f"group-1-trader-{i}", dict(zip(["side", "price"], quote)))
    item = task(run, "group-1-trader-4")
    backend = run.backends["asset-g1"]
    apply = backend.apply

    def lose_ack(operation):
        apply(operation)
        raise RuntimeError("lost asset settlement acknowledgement")

    monkeypatch.setattr(backend, "apply", lose_ack)
    answers = {"side": "Pass", "price": 0}
    try:
        with pytest.raises(RuntimeError, match="lost asset"):
            send(run, "group-1-trader-4", answers)
        saved = deepcopy(backend.snapshot("group-1").state)
        market = saved["ledger"]["market"]
        assert market["accounts"]["Trader 1"] == {
            "cash": 80,
            "units": 2,
            "dividends_received": 20,
        }
        assert market["accounts"]["Trader 2"] == {
            "cash": 140,
            "units": 0,
            "dividends_received": 0,
        }
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        run.submit("group-1-trader-4", item["id"], answers)
        assert run.backends["asset-g1"].snapshot("group-1").state == saved
        for i in range(1, 5):
            send(run, f"group-1-trader-{i}", {"acknowledge": "Continue"})
        next_item = task(run, "group-1-trader-1")
        assert next_item["step"] == "g1-r2-order"
        text = next_item["questions"][0]["question_text"]
        assert "Your cash: 80.0" in text and "Your asset units: 2" in text
        assert (
            "Expected remaining dividends per unit, including this period: 10.0" in text
        )
    finally:
        run.close()


def test_private_accounts_and_future_draws_do_not_enter_model_prompt(tmp_path):
    experiment = route_ai_players(
        load_template("asset-market").expand(
            {"rounds": 1, "initial_cash": [911, 901, 891, 843]}
        ),
        count=1,
        model="test",
        service="test",
        parameters={
            "canned_response": {
                "side": "Sell",
                "price": "20",
                "acknowledge": "Continue",
            }
        },
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        for i in [1, 2, 3]:
            send(
                run,
                f"group-1-trader-{i}",
                {"side": "Buy" if i == 1 else "Pass", "price": 61 if i == 1 else 0},
            )
        item = next(
            i
            for i in run.store.items(run.instance_id, step_name="g1-r1-order")
            if i["participant_id"] == "group-1-trader-4"
        )
        view = run.store.rendered_item(item["id"])["shared_state"]["ledger"]
        assert "accounts" not in view and "orders" not in view
        assert view["history"] == [] and view["last_dividend"] is None
        assert run.advance_automatic()
        result = next((tmp_path / "run/results").glob(item["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        assert (
            "Your cash: 843" in prompt
            and "zero value after the final dividend" in prompt
        )
        assert all(
            value not in prompt for value in ["911", "901", "891", "61", "asset-demo"]
        )
        assert run.advance_automatic()
    finally:
        run.close()
