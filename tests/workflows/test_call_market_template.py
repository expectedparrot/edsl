"""Allocation, privacy and recovery for the data-only call market."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import random

import pytest

from edsl.sharedstate.dsl_runtime import Runtime
from edsl.workflows.live import LiveWorkflow
from edsl.workflows.templates import load_template, route_ai_players


def task(run, name):
    return run.snapshot(name)["items"][0]


def state(run, group=1):
    return (
        run.backends[f"call-market-g{group}-r1"]
        .snapshot(f"group-{group}/round-1")
        .state["ledger"]
    )


def test_clearing_maximizes_feasible_volume_and_conserves_transfers():
    machine = (
        load_template("call-market").expand().states[0].definition.machines["ledger"]
    )
    runtime = Runtime()
    rng = random.Random(617)
    roster = machine.constants["roster"]
    options = ["Pass"] + list(range(0, 101, 10))
    for _ in range(30):
        orders = {
            s: {u: rng.choice(options) for u in ["Unit 1", "Unit 2"]} for s in roster
        }
        settled = []
        for order in [roster, list(reversed(roster))]:
            current = runtime.initial_state(machine)
            for slot in order:
                result = runtime.execute(
                    machine,
                    current,
                    "submit",
                    {"orders": orders[slot]},
                    current={"slot": slot},
                )
                assert result.event["status"] == "applied"
                current = result.state
            settled.append(current["settlement"])
        assert settled[0] == settled[1]
        out = settled[0]
        bids = [p for s in roster[:3] for p in orders[s].values() if p != "Pass"]
        asks = [p for s in roster[3:] for p in orders[s].values() if p != "Pass"]
        # Independent oracle: enumerate every possible half-tick clearing price.
        feasible = [
            min(sum(b >= p for b in bids), sum(a <= p for a in asks))
            for p in range(0, 101, 5)
        ]
        assert out["quantity"] == max(feasible)
        assert sum(out["transfers"].values()) == 0
        assert len(out["matches"]) == out["quantity"]
        surplus = 0
        for side, slots in [("buy", roster[:3]), ("sell", roster[3:])]:
            assert sum(len(out["traded_units"][s]) for s in slots) == out["quantity"]
            for slot in slots:
                filled = out["traded_units"][slot]
                assert len(filled) == len(set(filled)) <= 2
                assert out["transfers"][slot] == (1 if side == "sell" else -1) * len(
                    filled
                ) * (out["price"] or 0)
                for unit, limit in orders[slot].items():
                    if unit in filled:
                        assert limit != "Pass"
                        assert (
                            (limit >= out["price"])
                            if side == "buy"
                            else (limit <= out["price"])
                        )
                        amount = machine.constants[
                            "values" if side == "buy" else "costs"
                        ][slot][unit]
                        surplus += amount if side == "buy" else -amount
                    elif limit != "Pass" and out["price"] is not None:
                        assert (
                            (limit <= out["price"])
                            if side == "buy"
                            else (limit >= out["price"])
                        )
        assert sum(out["payoffs"].values()) == surplus
        assert (out["price"] is None) == (out["quantity"] == 0)
        replay = runtime.execute(
            machine,
            current,
            "submit",
            {"orders": orders[roster[0]]},
            current={"slot": roster[0]},
        )
        assert replay.state == current and replay.event["reason_code"] == "closed"


def test_concurrent_call_orders_stay_sealed_and_groups_are_independent(tmp_path):
    run = LiveWorkflow(
        load_template("call-market").expand({"groups": 2}), tmp_path / "run"
    )
    try:
        items = {a.name: task(run, a.name) for a in run.experiment.agents}
        frozen = {
            name: deepcopy(run.store.rendered_item(item["id"]))
            for name, item in items.items()
        }
        for item in frozen.values():
            view = item["shared_state"]["ledger"]
            assert (
                view["price"] is None
                and view["your_orders"] is None
                and view["your_payoff"] is None
            )
            assert not {"orders", "values", "costs", "matches"}.intersection(view)

        def send(name):
            orders = (
                {"Unit 1": 50, "Unit 2": 50}
                if name.startswith("group-1-")
                else {"Unit 1": "Pass", "Unit 2": "Pass"}
            )
            run.submit(name, items[name]["id"], {"orders": orders})

        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(send, items))
        assert state(run, 1)["settlement"]["quantity"] == 6
        assert state(run, 1)["settlement"]["price"] == 50
        assert state(run, 2)["settlement"]["quantity"] == 0
        for name, item in items.items():
            assert run.store.rendered_item(item["id"]) == frozen[name]
            before = deepcopy(state(run, 1))
            send(name)
            assert state(run, 1) == before
    finally:
        run.close()


def test_final_order_recovers_after_committed_settlement_loses_reply(
    tmp_path, monkeypatch
):
    experiment, case = load_template("call-market").rehearsal(
        "rejected-orders-bound-price"
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    responses = [r for r in case["responses"] if r["step"].endswith("-order")]
    for row in responses[:-1]:
        item = task(run, row["participant"])
        run.submit(row["participant"], item["id"], row["answers"])
    last = responses[-1]
    item = task(run, last["participant"])
    apply = run.backends["call-market-g1-r1"].apply

    def lose_ack(operation):
        apply(operation)
        raise RuntimeError("lost acknowledgement")

    monkeypatch.setattr(run.backends["call-market-g1-r1"], "apply", lose_ack)
    try:
        with pytest.raises(RuntimeError, match="lost acknowledgement"):
            run.submit(last["participant"], item["id"], last["answers"])
        recorded = deepcopy(state(run))
        assert recorded["settlement"]["price"] == 75
        assert recorded["settlement"]["quantity"] == 1
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        assert state(run) == recorded
        run.submit(last["participant"], item["id"], last["answers"])
        assert state(run) == recorded
        assert task(run, last["participant"])["step"] == "g1-r1-feedback"
    finally:
        run.close()


def test_call_market_model_receives_own_costs_and_submits_same_order_contract(tmp_path):
    experiment = route_ai_players(
        load_template("call-market").expand(),
        count=1,
        model="test",
        service="test",
        parameters={
            "canned_response": {
                "orders": {"Unit 1": 30, "Unit 2": 50},
                "acknowledge": "Continue",
            }
        },
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        item = next(
            i
            for i in run.store.items(run.instance_id, step_name="g1-r1-order")
            if i["participant_id"] == "group-1-seller-3"
        )
        assert run.advance_automatic()
        result = next((tmp_path / "run/results").glob(item["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        assert "Your private costs are Unit 1: 30, Unit 2: 50" in prompt
        assert "Your private values are Unit 1: 90" not in prompt
        assert state(run)["orders"]["Seller 3"] == {"Unit 1": 30, "Unit 2": 50}
        assert not state(run)["closed"]
    finally:
        run.close()
