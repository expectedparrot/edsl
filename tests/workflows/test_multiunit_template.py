"""Sealing, concurrent allocation and durable settlement for marginal bids."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json

import pytest

from edsl.workflows.live import LiveWorkflow
from edsl.workflows.templates import load_template, route_ai_players


def task(run, participant):
    return run.snapshot(participant)["items"][0]


def submit(run, participant, bids):
    item = task(run, participant)
    run.submit(participant, item["id"], {"bids": dict(zip(["Unit 1", "Unit 2"], bids))})
    return item


@pytest.mark.parametrize("rule", ["uniform", "discriminatory"])
def test_concurrent_bids_conserve_units_and_payments_without_revealing_peers(
    rule, tmp_path
):
    run = LiveWorkflow(
        load_template("multi-unit-auction").expand(
            {"groups": 2, "supply": 3, "payment_rule": rule}
        ),
        tmp_path / "run",
    )
    bids = [[100, 80], [90, 70], [60, 40]]
    try:
        items = {a.name: deepcopy(task(run, a.name)) for a in run.experiment.agents}
        submit(run, "group-1-bidder-1", bids[0])
        assert run.snapshot("group-1-bidder-1")["items"] == []
        assert task(run, "group-1-bidder-2") == items["group-1-bidder-2"]

        def send(name):
            run.submit(
                name,
                items[name]["id"],
                {"bids": dict(zip(["Unit 1", "Unit 2"], bids[int(name[-1]) - 1]))},
            )

        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(send, [p for p in items if p != "group-1-bidder-1"]))
        for g in [1, 2]:
            backend = run.backends[f"multiunit-g{g}-r1"]
            saved = deepcopy(backend.snapshot(f"group-{g}/round-1").state)
            settled = saved["ledger"]["settlement"]
            assert (
                sum(a["quantity"] for a in settled["accounts"].values())
                == len(settled["winners"])
                == 3
            )
            assert [
                settled["accounts"][s]["quantity"]
                for s in ["Bidder 1", "Bidder 2", "Bidder 3"]
            ] == [2, 1, 0]
            assert sum(a["payment"] for a in settled["accounts"].values()) == (
                210 if rule == "uniform" else 270
            )
            assert (
                sum(a["payoff"] + a["payment"] for a in settled["accounts"].values())
                == 270
            )
            send(f"group-{g}-bidder-1")
            assert backend.snapshot(f"group-{g}/round-1").state == saved
            item = task(run, f"group-{g}-bidder-2")
            view = run.store.rendered_item(item["id"])["shared_state"]["ledger"]
            assert set(view) == {"closed", "uniform_price", "your_account"}
            assert view["your_account"] == settled["accounts"]["Bidder 2"]
    finally:
        run.close()


def test_multiunit_settlement_lost_ack_does_not_allocate_twice(tmp_path, monkeypatch):
    experiment = load_template("multi-unit-auction").expand()
    run = LiveWorkflow(experiment, tmp_path / "run")
    submit(run, "group-1-bidder-1", [100, 80])
    submit(run, "group-1-bidder-2", [90, 70])
    last = task(run, "group-1-bidder-3")
    backend = run.backends["multiunit-g1-r1"]
    apply = backend.apply

    def lose_ack(operation):
        apply(operation)
        raise RuntimeError("lost allocation acknowledgement")

    monkeypatch.setattr(backend, "apply", lose_ack)
    try:
        with pytest.raises(RuntimeError, match="lost allocation"):
            run.submit(
                "group-1-bidder-3", last["id"], {"bids": {"Unit 1": 60, "Unit 2": 40}}
            )
        saved = deepcopy(backend.snapshot("group-1/round-1").state)
        assert saved["ledger"]["closed"]
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        run.submit(
            "group-1-bidder-3", last["id"], {"bids": {"Unit 1": 60, "Unit 2": 40}}
        )
        assert (
            run.backends["multiunit-g1-r1"].snapshot("group-1/round-1").state == saved
        )
        assert task(run, "group-1-bidder-3")["step"] == "g1-r1-feedback"
    finally:
        run.close()


def test_multiunit_model_gets_private_marginal_values_and_grid(tmp_path):
    experiment = load_template("multi-unit-auction").expand(
        {"values_1": [911, 910], "values_2": [901, 900], "values_3": [843, 842]}
    )
    bids = {"Unit 1": 50, "Unit 2": 30}
    experiment = route_ai_players(
        experiment,
        count=1,
        model="test",
        service="test",
        parameters={
            "canned_response": {"bids": json.dumps(bids), "acknowledge": "Continue"}
        },
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        submit(run, "group-1-bidder-1", [100, 80])
        submit(run, "group-1-bidder-2", [90, 70])
        decision = next(
            i
            for i in run.store.items(run.instance_id, step_name="g1-r1-bid")
            if i["participant_id"] == "group-1-bidder-3"
        )
        assert run.advance_automatic()
        assert run.store.item_answers(decision["id"]) == {"bids": bids}
        result = next((tmp_path / "run/results").glob(decision["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        assert (
            "Your first unit is worth 843" in prompt
            and "your second unit is worth 842" in prompt
        )
        assert "911" not in prompt and "901" not in prompt
        assert "highest-losing-bid uniform pricing" in prompt
        assert run.advance_automatic()
    finally:
        run.close()
