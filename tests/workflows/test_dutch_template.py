"""First accepted purchase, stale forms, and recovery for a data-only auction."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json

import pytest

from edsl.workflows.live import LiveWorkflow
from edsl.workflows.templates import load_template, route_ai_players


def task(run, person):
    return run.snapshot(person)["items"][0]


def test_pass_waits_buy_withdraws_peers_and_stale_buy_cannot_leave_intent(tmp_path):
    run = LiveWorkflow(load_template("dutch-auction").expand(), tmp_path / "run")
    names = [f"group-1-bidder-{i}" for i in [1, 2, 3]]
    try:
        items = {name: deepcopy(task(run, name)) for name in names}
        run.submit(names[0], items[names[0]]["id"], {"decision": "Pass"})
        assert not run.snapshot(names[0])["items"]
        assert task(run, names[2]) == items[names[2]]
        run.submit(names[1], items[names[1]]["id"], {"decision": "Buy"})
        assert all(task(run, name)["step"] == "g1-r1-feedback" for name in names)
        assert run.store.item(items[names[2]]["id"])["status"] == "superseded"
        with pytest.raises(ValueError, match="cannot accept"):
            run.submit(names[2], items[names[2]]["id"], {"decision": "Buy"})
        assert run.store.submission_intent(items[names[2]]["id"]) is None
        view = run.store.rendered_item(task(run, names[2])["id"])["shared_state"][
            "ledger"
        ]
        assert view["winner"] == "Bidder 2" and view["your_payoff"] == 0
        assert "passes" not in view and "payoffs" not in view
    finally:
        run.close()


def test_concurrent_purchases_allocate_exactly_one_item_per_group(tmp_path):
    run = LiveWorkflow(
        load_template("dutch-auction").expand({"groups": 2}), tmp_path / "run"
    )
    try:
        items = {a.name: task(run, a.name) for a in run.experiment.agents}

        def buy(name):
            try:
                run.submit(name, items[name]["id"], {"decision": "Buy"})
                return name
            except ValueError as exc:
                assert "cannot accept" in str(exc)
                return None

        with ThreadPoolExecutor(max_workers=6) as pool:
            accepted = [name for name in pool.map(buy, items) if name]
        assert len(accepted) == 2
        for g in [1, 2]:
            winner = next(name for name in accepted if name.startswith(f"group-{g}-"))
            backend = run.backends[f"dutch-g{g}-r1"]
            state = deepcopy(backend.snapshot(f"group-{g}/round-1").state)
            assert state["ledger"]["winner"] == f"Bidder {winner[-1]}"
            assert state["ledger"]["price"] == 100
            assert state["ledger"]["closed"]
            assert buy(winner) == winner
            assert backend.snapshot(f"group-{g}/round-1").state == state
    finally:
        run.close()


def test_lost_purchase_ack_recovers_winner_without_reallocation(tmp_path, monkeypatch):
    experiment = load_template("dutch-auction").expand()
    run = LiveWorkflow(experiment, tmp_path / "run")
    item = task(run, "group-1-bidder-1")
    backend = run.backends["dutch-g1-r1"]
    apply = backend.apply

    def lose_ack(operation):
        apply(operation)
        raise RuntimeError("lost purchase acknowledgement")

    monkeypatch.setattr(backend, "apply", lose_ack)
    try:
        with pytest.raises(RuntimeError, match="lost purchase"):
            run.submit("group-1-bidder-1", item["id"], {"decision": "Buy"})
        saved = deepcopy(backend.snapshot("group-1/round-1").state)
        assert saved["ledger"]["winner"] == "Bidder 1"
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        run.submit("group-1-bidder-1", item["id"], {"decision": "Buy"})
        assert run.backends["dutch-g1-r1"].snapshot("group-1/round-1").state == saved
        assert all(
            task(run, a.name)["step"] == "g1-r1-feedback" for a in run.experiment.agents
        )
    finally:
        run.close()


def test_model_purchase_releases_human_peers_and_uses_only_private_value(tmp_path):
    experiment = route_ai_players(
        load_template("dutch-auction").expand(
            {"value_1": 911, "value_2": 901, "value_3": 843}
        ),
        count=1,
        model="test",
        service="test",
        parameters={"canned_response": {"decision": "Buy", "acknowledge": "Continue"}},
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        decision = next(
            i
            for i in run.store.items(run.instance_id, step_name="g1-r1-price-1")
            if i["participant_id"] == "group-1-bidder-3"
        )
        assert run.advance_automatic()
        assert run.store.item_answers(decision["id"]) == {"decision": "Buy"}
        result = next((tmp_path / "run/results").glob(decision["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        assert (
            "private item value is 843" in prompt
            and "911" not in prompt
            and "901" not in prompt
        )
        assert task(run, "group-1-bidder-1")["step"] == "g1-r1-feedback"
        assert run.advance_automatic()
    finally:
        run.close()


def test_negative_final_price_rejected():
    with pytest.raises(ValueError, match="nonnegative"):
        load_template("dutch-auction").expand({"opening_price": 10})
