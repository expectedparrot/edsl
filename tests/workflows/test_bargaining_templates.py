"""Branching, independent negotiations, model prompts, and accepted-write recovery."""

from copy import deepcopy
import json

import pytest

from edsl.workflows.live import LiveWorkflow
from edsl.workflows.templates import load_template, route_ai_players


def task(run, name):
    return run.snapshot(name)["items"][0]


def submit(run, name, answer):
    current = task(run, name)
    run.submit(name, current["id"], answer)
    return current


def state(run, scope="group-1/round-1"):
    return run.backends["bargaining-ledger"].snapshot(scope).state["bargain"]


def test_early_agreement_skips_future_offers_and_cannot_be_overwritten(tmp_path):
    experiment = load_template("alternating-offers").expand({"rounds": 1})
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        submit(run, "group-1-A", {"offer": 40})
        submit(run, "group-1-B", {"decision": "Accept"})
        settled = deepcopy(state(run))
        assert settled["payoffs"] == {"A": 60, "B": 40}
        future = run.store.items(run.instance_id, step_name="g1-r1-offer-2")[0]
        assert future["status"] == "skipped"
        assert run.store.rendered_item(future["id"]) is None
        with pytest.raises(ValueError, match="not ready"):
            run.submit("group-1-B", future["id"], {"offer": 100})
        assert state(run) == settled
    finally:
        run.close()


def test_bargaining_resumes_after_lost_settlement_ack_and_starts_fresh_round(
    tmp_path, monkeypatch
):
    experiment = load_template("alternating-offers").expand({"rounds": 2})
    run = LiveWorkflow(experiment, tmp_path / "run")
    submit(run, "group-1-A", {"offer": 40})
    submit(run, "group-1-B", {"decision": "Reject"})
    submit(run, "group-1-B", {"offer": 30})
    response = task(run, "group-1-A")
    # Snapshot questions add browser-only display_text. Compare the complete
    # persisted render with its own pre-failure value across recovery.
    frozen = deepcopy(run.store.rendered_item(response["id"]))
    real_apply = run.backends["bargaining-ledger"].apply

    def lose_ack(operation):
        real_apply(operation)
        raise RuntimeError("lost settlement acknowledgement")

    monkeypatch.setattr(run.backends["bargaining-ledger"], "apply", lose_ack)
    try:
        with pytest.raises(RuntimeError, match="lost settlement"):
            run.submit("group-1-A", response["id"], {"decision": "Accept"})
        assert state(run)["payoffs"] == {"A": 15, "B": 35}
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        assert state(run)["payoffs"] == {"A": 15, "B": 35}
        assert run.store.rendered_item(response["id"]) == frozen
        submit(run, "group-1-A", {"acknowledge": "Continue"})
        submit(run, "group-1-B", {"acknowledge": "Continue"})
        assert state(run, "group-1/round-2")["factor_a"] == 1
        assert state(run, "group-1/round-2")["payoffs"] == {}
        assert (
            "Your payoff is 15"
            in task(run, "group-1-A")["questions"][0]["question_text"]
        )
        submit(run, "group-1-A", {"offer": 10})
        submit(run, "group-1-B", {"decision": "Accept"})
        assert state(run, "group-1/round-2")["payoffs"] == {"A": 90, "B": 10}
        assert state(run)["payoffs"] == {"A": 15, "B": 35}
    finally:
        run.close()


def test_ai_counteroffer_uses_own_response_history_and_correct_discount(tmp_path):
    experiment = load_template("alternating-offers").expand({"rounds": 1})
    experiment = route_ai_players(
        experiment,
        count=1,
        model="test",
        service="test",
        parameters={
            "canned_response": {
                "decision": "Reject",
                "offer": "30",
                "acknowledge": "Continue",
            }
        },
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        submit(run, "group-1-A", {"offer": 40})
        assert run.advance_automatic()  # B rejects A's offer.
        offer = run.store.items(run.instance_id, step_name="g1-r1-offer-2")[0]
        assert run.advance_automatic()  # B proposes 30 to A.
        saved = run.store.rendered_item(offer["id"])
        assert len(saved["participant_history"]) == 1
        assert saved["participant_history"][0]["answer"] == "Reject"
        result_file = next((tmp_path / "run/results").glob(offer["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result_file.read_text())["data"][0]["prompt"])
        assert "Your previous experience" in prompt
        assert 'Your answer: \\"Reject\\"' in prompt
        assert "multiplied by 0.5" in prompt
        submit(run, "group-1-A", {"decision": "Accept"})
        assert state(run)["payoffs"] == {"A": 15, "B": 35}
    finally:
        run.close()


def test_gift_worker_observes_only_own_group_wage(tmp_path):
    experiment = load_template("gift-exchange").expand({"groups": 2, "rounds": 1})
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        submit(run, "group-1-employer", {"wage": 20})
        submit(run, "group-2-employer", {"wage": 90})
        one = task(run, "group-1-worker")["questions"][0]["question_text"]
        two = task(run, "group-2-worker")["questions"][0]["question_text"]
        assert "wage of 20" in one and "wage of 90" not in one
        assert "wage of 90" in two and "wage of 20" not in two
    finally:
        run.close()
