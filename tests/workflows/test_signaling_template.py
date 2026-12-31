"""Private ability, sealed wage competition, and sunk signaling costs."""

from copy import deepcopy
import json

import pytest

from edsl.workflows.live import LiveWorkflow
from edsl.workflows.templates import load_template, route_ai_players


def task(run, name):
    return run.snapshot(name)["items"][0]


def send(run, name, answers):
    item = task(run, name)
    run.submit(name, item["id"], answers)
    return item


def test_same_signal_hides_ability_and_peer_wage_until_settlement(tmp_path):
    views = []
    for index, seed in enumerate(
        ["signal-private-a", "signal-private-b", "signal-private-c"]
    ):
        run = LiveWorkflow(
            load_template("costly-signaling").expand({"seed": seed}),
            tmp_path / str(index),
        )
        try:
            assert not run.snapshot("group-1-employer-1")["items"]
            send(run, "group-1-worker", {"education": 2})
            one = deepcopy(task(run, "group-1-employer-1"))
            two = deepcopy(task(run, "group-1-employer-2"))
            views.append(one["questions"])
            view = run.store.rendered_item(one["id"])["shared_state"]["ledger"]
            assert (
                view["ability"] is None
                and view["productivity"] is None
                and view["unit_cost"] is None
            )
            send(run, "group-1-employer-1", {"offer": "Make offer", "wage": 37})
            assert task(run, "group-1-employer-2") == two
            send(run, "group-1-employer-2", {"offer": "Make offer", "wage": 38})
            feedback = run.store.rendered_item(task(run, "group-1-employer-2")["id"])[
                "shared_state"
            ]["ledger"]
            assert feedback["wage"] == 38 and feedback["ability"] in {"High", "Low"}
            assert "offers" not in feedback
        finally:
            run.close()
    assert all(view == views[0] for view in views)


def test_wage_settlement_recovers_without_duplicate_cost_or_hire(tmp_path, monkeypatch):
    experiment = load_template("costly-signaling").expand({"high_percent": 0})
    run = LiveWorkflow(experiment, tmp_path / "run")
    send(run, "group-1-worker", {"education": 2})
    send(run, "group-1-employer-1", {"offer": "No offer", "wage": 60})
    item = task(run, "group-1-employer-2")
    backend = run.backends["signaling-g1-r1"]
    apply = backend.apply

    def lose_ack(operation):
        apply(operation)
        raise RuntimeError("lost wage acknowledgement")

    monkeypatch.setattr(backend, "apply", lose_ack)
    answers = {"offer": "No offer", "wage": 60}
    try:
        with pytest.raises(RuntimeError, match="lost wage"):
            run.submit("group-1-employer-2", item["id"], answers)
        saved = deepcopy(backend.snapshot("group-1/round-1").state)
        assert saved["ledger"]["settlement"]["payoffs"]["worker"] == -16
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        run.submit("group-1-employer-2", item["id"], answers)
        assert (
            run.backends["signaling-g1-r1"].snapshot("group-1/round-1").state == saved
        )
        assert task(run, "group-1-worker")["step"] == "g1-r1-feedback"
    finally:
        run.close()


def test_model_employer_observes_education_without_worker_type_or_other_bid(tmp_path):
    experiment = route_ai_players(
        load_template("costly-signaling").expand(),
        count=1,
        model="test",
        service="test",
        parameters={
            "canned_response": {
                "offer": "Make offer",
                "wage": "38",
                "acknowledge": "Continue",
            }
        },
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        send(run, "group-1-worker", {"education": 2})
        send(run, "group-1-employer-1", {"offer": "Make offer", "wage": 37})
        item = next(
            i
            for i in run.store.items(run.instance_id, step_name="g1-r1-offer")
            if i["participant_id"] == "group-1-employer-2"
        )
        assert run.advance_automatic()
        result = next((tmp_path / "run/results").glob(item["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        assert (
            "Observed education: 2" in prompt
            and "ability has not been revealed" in prompt
        )
        assert (
            "Your private ability is" not in prompt
            and "37" not in prompt
            and "signaling-demo" not in prompt
        )
        assert run.store.item_answers(item["id"]) == {"offer": "Make offer", "wage": 38}
        assert run.advance_automatic()
    finally:
        run.close()
