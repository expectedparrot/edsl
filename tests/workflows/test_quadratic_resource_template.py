"""Resource externalities, exact accounting, and persistent group isolation."""

from copy import deepcopy
import json

import pytest

from edsl.sharedstate.dsl_runtime import Runtime
from edsl.workflows.live import LiveWorkflow
from edsl.workflows.templates import load_template, route_ai_players


def test_native_default_has_declared_social_optimum_and_nash_profile():
    runtime = Runtime()
    machine = (
        load_template("quadratic-resource")
        .expand()
        .states[0]
        .definition.machines["ledger"]
    )

    def settle(efforts):
        state = runtime.initial_state(machine)
        for i, effort in enumerate(efforts, 1):
            state = runtime.execute(
                machine,
                state,
                "invest",
                {"allocation": {"Resource": effort, "Outside": 10 - effort}},
                current={"slot": f"Player {i}"},
            ).state
        assert (
            sum(state["payoffs"].values()) == state["output"] + (40 - sum(efforts)) * 2
        )
        return state

    baseline = settle([8, 8, 8, 8])
    for player in range(4):
        for effort in range(11):
            choices = [8, 8, 8, 8]
            choices[player] = effort
            assert (
                settle(choices)["payoffs"][f"Player {player + 1}"]
                <= baseline["payoffs"][f"Player {player + 1}"]
            )
    welfare = []
    for total in range(41):
        left = total
        efforts = []
        for _ in range(4):
            effort = min(10, left)
            efforts.append(effort)
            left -= effort
        welfare.append(sum(settle(efforts)["payoffs"].values()))
    assert max(welfare) == 180 and welfare.index(max(welfare)) == 20
    assert sum(baseline["payoffs"].values()) == 144


def test_recovery_preserves_sealed_allocation_and_other_group(tmp_path, monkeypatch):
    experiment = load_template("quadratic-resource").expand({"groups": 2})
    run = LiveWorkflow(experiment, tmp_path / "run")
    other = deepcopy(run.snapshot("group-2-player-1")["items"][0])
    last = deepcopy(run.snapshot("group-1-player-4")["items"][0])
    answers = {"allocation": {"Resource": 5, "Outside": 5}}
    for i in [1, 2, 3]:
        person = f"group-1-player-{i}"
        run.submit(person, run.snapshot(person)["items"][0]["id"], answers)
    assert run.snapshot("group-1-player-4")["items"][0] == last
    backend = run.backends["quadratic-resource-g1-r1"]
    apply = backend.apply

    def lose_ack(operation):
        apply(operation)
        raise RuntimeError("lost resource acknowledgement")

    monkeypatch.setattr(backend, "apply", lose_ack)
    try:
        with pytest.raises(RuntimeError, match="lost resource"):
            run.submit("group-1-player-4", last["id"], answers)
        saved = deepcopy(backend.snapshot("group-1/round-1").state)
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        run.submit("group-1-player-4", last["id"], answers)
        assert (
            run.backends["quadratic-resource-g1-r1"].snapshot("group-1/round-1").state
            == saved
        )
        assert run.snapshot("group-2-player-1")["items"][0] == other
        assert run.snapshot("group-1-player-4")["items"][0]["step"] == "g1-r1-feedback"
    finally:
        run.close()


def test_model_observes_resource_rule_without_sealed_peer_effort(tmp_path):
    experiment = route_ai_players(
        load_template("quadratic-resource").expand(),
        count=1,
        model="test",
        service="test",
        parameters={
            "canned_response": {
                "allocation": json.dumps({"Resource": 5, "Outside": 5}),
                "acknowledge": "Continue",
            }
        },
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        for i in [1, 2, 3]:
            person = f"group-1-player-{i}"
            run.submit(
                person,
                run.snapshot(person)["items"][0]["id"],
                {"allocation": {"Resource": 8, "Outside": 2}},
            )
        item = next(
            i
            for i in run.store.items(run.instance_id, step_name="g1-r1-invest")
            if i["participant_id"] == "group-1-player-4"
        )
        assert run.advance_automatic()
        result = next((tmp_path / "run/results").glob(item["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        assert "12 * X - 0.25 * X^2" in prompt
        assert "Player 1 invested" not in prompt and "Resource output:" not in prompt
        assert run.advance_automatic()
    finally:
        run.close()


def test_invalid_production_range_is_rejected_before_launch():
    with pytest.raises(ValueError, match="nonnegative"):
        load_template("quadratic-resource").expand({"endowment": 17})
