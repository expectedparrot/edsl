"""Sequential information sets and sealed peer reports use native shared state."""

from concurrent.futures import ThreadPoolExecutor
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


def test_cascade_only_current_player_is_ready_and_history_is_ordered(tmp_path):
    experiment = load_template("information-cascade").expand(
        {"players": 12, "groups": 2}
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        group_two = deepcopy(task(run, "group-2-player-1"))
        for i in range(1, 13):
            name = f"group-1-player-{i}"
            item = task(run, name)
            view = run.store.rendered_item(item["id"])["shared_state"]["ledger"]
            assert view["truth"] is None and view["own_payoff"] is None
            assert "signals" not in view
            assert [r["position"] for r in view["prior_predictions"]] == [
                str(j) for j in range(1, i)
            ]
            for j in range(i + 1, 13):
                assert run.snapshot(f"group-1-player-{j}")["items"] == []
            if i == 1:
                future = run.store.items(run.instance_id, step_name="g1-r1-predict-2")[
                    0
                ]
                with pytest.raises(ValueError, match="not ready"):
                    run.submit("group-1-player-2", future["id"], {"prediction": "Red"})
                assert run.store.submission_intent(future["id"]) is None
            run.submit(name, item["id"], {"prediction": "Red" if i % 2 else "Blue"})
            assert task(run, "group-2-player-1") == group_two
        feedback = task(run, "group-1-player-1")
        assert run.store.rendered_item(feedback["id"])["shared_state"]["ledger"][
            "truth"
        ] in {"Red", "Blue"}
    finally:
        run.close()


def test_cascade_recovers_mid_sequence_without_reroll_or_duplicate_choice(
    tmp_path, monkeypatch
):
    experiment = load_template("information-cascade").expand({"players": 3})
    run = LiveWorkflow(experiment, tmp_path / "run")
    submit(run, "group-1-player-1", {"prediction": "Red"})
    second = task(run, "group-1-player-2")
    frozen = deepcopy(run.store.rendered_item(second["id"]))
    backend = run.backends["cascade-g1-r1"]
    apply = backend.apply

    def lose_ack(operation):
        apply(operation)
        raise RuntimeError("lost acknowledgement")

    monkeypatch.setattr(backend, "apply", lose_ack)
    try:
        with pytest.raises(RuntimeError, match="lost acknowledgement"):
            run.submit("group-1-player-2", second["id"], {"prediction": "Blue"})
        recorded = deepcopy(backend.snapshot("group-1/round-1").state)
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        assert (
            run.backends["cascade-g1-r1"].snapshot("group-1/round-1").state == recorded
        )
        assert run.store.rendered_item(second["id"]) == frozen
        run.submit("group-1-player-2", second["id"], {"prediction": "Blue"})
        third = task(run, "group-1-player-3")
        view = run.store.rendered_item(third["id"])["shared_state"]["ledger"]
        assert view["prior_predictions"] == [
            {"position": "1", "prediction": "Red"},
            {"position": "2", "prediction": "Blue"},
        ]
        assert view["truth"] is None
    finally:
        run.close()


def test_peer_reports_remain_frozen_and_settle_once_under_concurrency(tmp_path):
    experiment = load_template("peer-prediction").expand({"groups": 2})
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        tasks = {a.name: task(run, a.name) for a in experiment.agents}
        frozen = {
            name: deepcopy(run.store.rendered_item(item["id"]))
            for name, item in tasks.items()
        }
        for saved in frozen.values():
            view = saved["shared_state"]["ledger"]
            assert view["peer_report"] is None and view["own_payoff"] is None
            assert "truth" not in view and "signals" not in view

        def send(name):
            report = "Red" if name.startswith("group-1-") else "Blue"
            run.submit(name, tasks[name]["id"], {"report": report})

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(send, tasks))
        for group, color in [(1, "Red"), (2, "Blue")]:
            state = (
                run.backends[f"peer-prediction-g{group}-r1"]
                .snapshot(f"group-{group}/round-1")
                .state["ledger"]
            )
            assert state["reports"] == dict.fromkeys(["1", "2", "3", "4"], color)
            assert state["payoffs"] == dict.fromkeys(["1", "2", "3", "4"], 85.9375)
            assert state["closed"]
        before = deepcopy(
            run.backends["peer-prediction-g1-r1"].snapshot("group-1/round-1").state
        )
        send("group-1-player-1")
        assert (
            run.backends["peer-prediction-g1-r1"].snapshot("group-1/round-1").state
            == before
        )
        for name, item in tasks.items():
            assert run.store.rendered_item(item["id"]) == frozen[name]
    finally:
        run.close()


@pytest.mark.parametrize(
    "name,question",
    [("information-cascade", "prediction"), ("peer-prediction", "report")],
)
def test_last_model_player_receives_only_authorized_information(
    name, question, tmp_path
):
    experiment = load_template(name).expand({"players": 4})
    experiment = route_ai_players(
        experiment,
        count=1,
        model="test",
        service="test",
        parameters={"canned_response": {question: "Red", "acknowledge": "Continue"}},
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        for i, choice in enumerate(["Red", "Blue", "Red"], 1):
            submit(run, f"group-1-player-{i}", {question: choice})
        step = "g1-r1-predict-4" if name == "information-cascade" else "g1-r1-report"
        item = next(
            i
            for i in run.store.items(run.instance_id, step_name=step)
            if i["participant_id"] == "group-1-player-4"
        )
        view = run.store.rendered_item(item["id"])["shared_state"]["ledger"]
        assert run.advance_automatic()
        result = next((tmp_path / "run/results").glob(item["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        assert "Your private signal is " + view["private_signal"] in prompt
        if name == "information-cascade":
            assert "Position 1 chose Red;" in prompt
            assert "Position 2 chose Blue;" in prompt
            assert "Position 3 chose Red;" in prompt
        else:
            assert "Your reference peer is Position 1." in prompt
            assert "Position 1 reported" not in prompt
            assert view["peer_report"] is None
    finally:
        run.close()


@pytest.mark.parametrize(
    "name,parameters",
    [
        ("information-cascade", {"signal_numerator": 4, "signal_denominator": 3}),
        ("peer-prediction", {"signal_numerator": 1, "signal_denominator": 2}),
        ("peer-prediction", {"prior_percent": 0}),
        ("peer-prediction", {"players": 1}),
    ],
)
def test_invalid_information_treatments_rejected(name, parameters):
    with pytest.raises(ValueError):
        load_template(name).expand(parameters)
