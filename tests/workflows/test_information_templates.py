"""Private views, literal messages, probabilistic scoring, and settlement recovery."""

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


def test_receiver_private_view_and_groups_do_not_disclose_state(tmp_path):
    experiment = load_template("sender-receiver").expand({"groups": 2})
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        first = task(run, "group-1-sender")
        observed = run.store.rendered_item(first["id"])["shared_state"]["ledger"]
        assert type(observed["truth"]) is int
        assert run.snapshot("group-1-receiver")["items"] == []
        untouched = deepcopy(task(run, "group-2-sender"))
        send(run, "group-1-sender", {"message": "State 3"})
        receiver = task(run, "group-1-receiver")
        view = run.store.rendered_item(receiver["id"])["shared_state"]["ledger"]
        assert view["truth"] is None
        assert view["payoffs"] == {}
        assert view["message"] == "State 3"
        assert task(run, "group-2-sender") == untouched
        with pytest.raises(PermissionError):
            run.submit("group-2-receiver", receiver["id"], {"action": 3})
        send(run, "group-1-receiver", {"action": 3})
        feedback = task(run, "group-1-receiver")
        revealed = run.store.rendered_item(feedback["id"])["shared_state"]["ledger"]
        assert revealed["truth"] == observed["truth"]
    finally:
        run.close()


@pytest.mark.parametrize(
    "message",
    [
        "{{ 7 * 7 }}",
        "{% if true %}not executable{% endif %}",
        "{{ participant.group }} {{ 7 * 7 }} {% if participant.role %}literal{% endif %} <script>alert(1)</script>",
    ],
)
def test_free_message_is_literal_in_edsl_receiver_prompt(tmp_path, message):
    experiment = load_template("sender-receiver").expand(
        {"message_format": "free_text"}
    )
    experiment = route_ai_players(
        experiment,
        count=1,
        model="test",
        service="test",
        parameters={"canned_response": {"action": "2", "acknowledge": "Continue"}},
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        send(run, "group-1-sender", {"message": message})
        item = run.store.items(run.instance_id, step_name="g1-r1-act")[0]
        frozen = run.store.rendered_item(item["id"])
        assert message in frozen["survey"]["questions"][0]["question_text"]
        assert run.advance_automatic()
        result = next((tmp_path / "run/results").glob(item["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        assert message in prompt
        assert "Sender message: 49" not in prompt
        assert run.store.item_answers(item["id"]) == {"action": 2}
    finally:
        run.close()


@pytest.mark.parametrize(
    "template_name,state_id,actor,answers",
    [
        ("sender-receiver", "communication-g1-r1", "group-1-receiver", {"action": 2}),
        ("belief-elicitation", "belief-g1-r1", "group-1-player", {"probability": 37.5}),
    ],
)
def test_information_settlement_recovers_after_lost_ack(
    template_name, state_id, actor, answers, tmp_path, monkeypatch
):
    experiment = load_template(template_name).expand()
    run = LiveWorkflow(experiment, tmp_path / "run")
    if template_name == "sender-receiver":
        send(run, "group-1-sender", {"message": "State 2"})
    item = task(run, actor)
    frozen = deepcopy(run.store.rendered_item(item["id"]))
    backend = run.backends[state_id]
    actual_apply = backend.apply

    def lose_ack(operation):
        actual_apply(operation)
        raise RuntimeError("lost settlement acknowledgement")

    monkeypatch.setattr(backend, "apply", lose_ack)
    try:
        with pytest.raises(RuntimeError, match="lost settlement"):
            run.submit(actor, item["id"], answers)
        settled = deepcopy(backend.snapshot("group-1/round-1").state)
        assert settled["ledger"]["closed"]
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        assert run.backends[state_id].snapshot("group-1/round-1").state == settled
        assert run.store.rendered_item(item["id"]) == frozen
        run.submit(actor, item["id"], answers)
        assert run.backends[state_id].snapshot("group-1/round-1").state == settled
        assert task(run, actor)["step"] == "g1-r1-feedback"
    finally:
        run.close()


def test_belief_model_sees_signal_without_event_or_benchmark(tmp_path):
    experiment = load_template("belief-elicitation").expand()
    experiment = route_ai_players(
        experiment,
        count=1,
        model="test",
        service="test",
        parameters={
            "canned_response": {"probability": "75", "acknowledge": "Continue"}
        },
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        item = run.store.items(run.instance_id, step_name="g1-r1-report")[0]
        saved = run.store.rendered_item(item["id"])
        view = saved["shared_state"]["ledger"]
        assert view["event"] is None and view["benchmark_percent"] is None
        assert run.advance_automatic()
        result = next((tmp_path / "run/results").glob(item["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        assert "private signal: " + view["signal"] in prompt
        assert "Bayesian benchmark" not in prompt and "Event:" not in prompt
        state = run.backends["belief-g1-r1"].snapshot("group-1/round-1").state["ledger"]
        assert state["report"] == 75
        assert state["payoff"] == 100 * (1 - (0.75 - int(state["event"])) ** 2)
    finally:
        run.close()


@pytest.mark.parametrize("seed", ["benchmark-one", "benchmark-two", "benchmark-three"])
def test_bayesian_benchmark_matches_asymmetric_prior(seed, tmp_path):
    experiment = load_template("belief-elicitation").expand(
        {"seed": seed, "prior_percent": 25, "signal_accuracy": 75}
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        question = task(run, "group-1-player")
        view = run.store.rendered_item(question["id"])["shared_state"]["ledger"]
        assert view["benchmark_percent"] is None
        send(run, "group-1-player", {"probability": 40})
        feedback = task(run, "group-1-player")
        settled = run.store.rendered_item(feedback["id"])["shared_state"]["ledger"]
        assert settled["benchmark_percent"] == (50 if view["signal"] == "Red" else 10)
    finally:
        run.close()
