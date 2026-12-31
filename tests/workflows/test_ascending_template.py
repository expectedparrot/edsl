"""Irreversible exit and sealed price-level barriers in the ascending auction."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json

import pytest

from edsl.workflows.live import LiveWorkflow
from edsl.workflows.templates import load_template, route_ai_players


def task(run, person):
    return run.snapshot(person)["items"][0]


def send(run, i, decision):
    person = f"group-1-bidder-{i}"
    item = task(run, person)
    run.submit(person, item["id"], {"decision": decision})
    return item


def test_exits_remain_sealed_until_barrier_and_dropped_bidder_cannot_reenter(tmp_path):
    run = LiveWorkflow(
        load_template("ascending-auction").expand({"price_levels": 3}), tmp_path / "run"
    )
    try:
        peer = deepcopy(task(run, "group-1-bidder-3"))
        dropped = send(run, 1, "Drop")
        assert task(run, "group-1-bidder-3") == peer
        send(run, 2, "Stay")
        assert not run.snapshot("group-1-bidder-1")["items"]
        send(run, 3, "Stay")
        assert not run.snapshot("group-1-bidder-1")["items"]
        for i in [2, 3]:
            item = task(run, f"group-1-bidder-{i}")
            assert item["step"] == f"g1-r1-price-2-bidder-{i}"
            view = run.store.rendered_item(item["id"])["shared_state"]["ledger"]
            assert view["active_count"] == 2 and view["clock_price"] == 20
            assert "choices" not in view and "active" not in view
        with pytest.raises(ValueError):
            run.submit("group-1-bidder-1", dropped["id"], {"decision": "Stay"})
        # A malicious API request for a skipped later step also cannot reenter.
        skipped = run.store.items(run.instance_id, step_name="g1-r1-price-2-bidder-1")[
            0
        ]
        with pytest.raises(ValueError, match="not ready"):
            run.submit("group-1-bidder-1", skipped["id"], {"decision": "Stay"})
        assert run.store.submission_intent(skipped["id"]) is None
        send(run, 3, "Drop")
        send(run, 2, "Drop")
        ledger = (
            run.backends["ascending-g1-r1"].snapshot("group-1/round-1").state["ledger"]
        )
        assert ledger["winner"] == "Bidder 2" and ledger["price"] == 0
        assert task(run, "group-1-bidder-1")["step"] == "g1-r1-feedback"
    finally:
        run.close()


def test_concurrent_final_stays_use_priority_not_arrival(tmp_path):
    run = LiveWorkflow(
        load_template("ascending-auction").expand(
            {"price_levels": 1, "opening_price": 50}
        ),
        tmp_path / "run",
    )
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(lambda i: send(run, i, "Stay"), [3, 2, 1]))
        ledger = (
            run.backends["ascending-g1-r1"].snapshot("group-1/round-1").state["ledger"]
        )
        assert ledger["winner"] == "Bidder 1" and ledger["price"] == 50
        assert ledger["payoffs"] == {"Bidder 1": 70, "Bidder 2": 0, "Bidder 3": 0}
    finally:
        run.close()


def test_restart_after_price_advance_does_not_advance_twice(tmp_path, monkeypatch):
    experiment = load_template("ascending-auction").expand({"price_levels": 3})
    run = LiveWorkflow(experiment, tmp_path / "run")
    send(run, 1, "Drop")
    send(run, 2, "Stay")
    item = task(run, "group-1-bidder-3")
    backend = run.backends["ascending-g1-r1"]
    apply = backend.apply

    def lose_ack(operation):
        apply(operation)
        raise RuntimeError("lost price advance acknowledgement")

    monkeypatch.setattr(backend, "apply", lose_ack)
    try:
        with pytest.raises(RuntimeError, match="lost price"):
            send(run, 3, "Stay")
        saved = deepcopy(backend.snapshot("group-1/round-1").state)
        assert saved["ledger"]["index"] == 2
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        run.submit("group-1-bidder-3", item["id"], {"decision": "Stay"})
        assert (
            run.backends["ascending-g1-r1"].snapshot("group-1/round-1").state == saved
        )
        assert task(run, "group-1-bidder-3")["step"] == "g1-r1-price-2-bidder-3"
        assert not run.snapshot("group-1-bidder-1")["items"]
    finally:
        run.close()


def test_model_sees_private_value_and_sealed_active_count(tmp_path):
    experiment = route_ai_players(
        load_template("ascending-auction").expand(
            {"price_levels": 2, "value_1": 911, "value_2": 901, "value_3": 843}
        ),
        count=1,
        model="test",
        service="test",
        parameters={"canned_response": {"decision": "Stay", "acknowledge": "Continue"}},
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        decision = run.store.items(run.instance_id, step_name="g1-r1-price-1-bidder-3")[
            0
        ]
        send(run, 1, "Drop")
        send(run, 2, "Drop")
        assert run.advance_automatic()
        result = next((tmp_path / "run/results").glob(decision["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        assert "private item value is 843" in prompt and "Active bidders: 3" in prompt
        assert "911" not in prompt and "901" not in prompt
        assert (
            run.backends["ascending-g1-r1"]
            .snapshot("group-1/round-1")
            .state["ledger"]["winner"]
            == "Bidder 3"
        )
    finally:
        run.close()
