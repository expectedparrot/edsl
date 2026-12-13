"""Capacity, priority, outside-option and privacy checks through native workflows."""

from copy import deepcopy
import json
import random

import pytest

from edsl.sharedstate.dsl_runtime import Runtime
from edsl.workflows.live import LiveWorkflow
from edsl.workflows.templates import load_template, route_ai_players

SCHOOLS = ["North", "South", "East"]
PEOPLE = [f"Applicant {i}" for i in range(1, 5)]


def task(run, i):
    return run.snapshot(f"group-1-applicant-{i}")["items"][0]


def submit(run, i, ranking):
    item = task(run, i)
    run.submit(f"group-1-applicant-{i}", item["id"], {"ranking": ranking})
    return item


@pytest.mark.parametrize("name", ["deferred-acceptance", "serial-dictatorship"])
@pytest.mark.parametrize("seed", [11, 23])
def test_native_matching_obeys_capacity_and_declared_priority(name, seed, tmp_path):
    rng = random.Random(seed)
    capacities = {s: rng.randrange(3) for s in SCHOOLS}
    orders = {s: rng.sample(PEOPLE, 4) for s in SCHOOLS}
    priority = rng.sample(PEOPLE, 4)
    parameters = {f"capacity_{s.lower()}": n for s, n in capacities.items()}
    parameters.update(
        {f"priority_{s.lower()}": p for s, p in orders.items()}
        if name == "deferred-acceptance"
        else {"priority_order": priority}
    )
    rankings = {p: rng.sample(SCHOOLS + ["Unmatched"], 4) for p in PEOPLE}
    acceptable = {p: r[: r.index("Unmatched")] for p, r in rankings.items()}
    run = LiveWorkflow(load_template(name).expand(parameters), tmp_path / "run")
    try:
        backend = run.backends[f"{name}-g1-r1"]
        # The serialized mechanism must work without the registered reference
        # algorithms; its fold/iteration expressions are the whole mechanism.
        backend.runtime = Runtime()
        for i in [4, 2, 1, 3]:
            submit(run, i, rankings[PEOPLE[i - 1]])
        allocation = backend.snapshot("group-1/round-1").state["ledger"]["allocation"]
        if name == "deferred-acceptance":
            held = allocation["held"]
            assigned = {p: school for school, people in held.items() for p in people}
            for p in PEOPLE:
                current = assigned.get(p)
                better = (
                    acceptable[p][: acceptable[p].index(current)]
                    if current
                    else acceptable[p]
                )
                for school in better:
                    assert len(held[school]) == capacities[school]
                    assert all(
                        orders[school].index(other) < orders[school].index(p)
                        for other in held[school]
                    )
        else:
            assigned = allocation["assignments"]
            remaining = capacities.copy()
            for p in priority:
                wanted = next(
                    (school for school in acceptable[p] if remaining[school]), None
                )
                assert assigned.get(p) == wanted
                if wanted:
                    remaining[wanted] -= 1
            assert remaining == allocation["remaining"]
        assert all(school in acceptable[p] for p, school in assigned.items())
        assert all(
            sum(s == school for s in assigned.values()) <= capacity
            for school, capacity in capacities.items()
        )
        for i, p in enumerate(PEOPLE, 1):
            feedback = task(run, i)
            view = run.store.rendered_item(feedback["id"])["shared_state"]["ledger"]
            assert set(view) == {"assignment", "payoff", "closed", "priorities"}
            assert view["assignment"] == assigned.get(p, "Unmatched")
    finally:
        run.close()


@pytest.mark.parametrize("name", ["deferred-acceptance", "serial-dictatorship"])
def test_matching_is_sealed_and_recovers_lost_settlement_ack(
    name, tmp_path, monkeypatch
):
    experiment = load_template(name).expand()
    run = LiveWorkflow(experiment, tmp_path / "run")
    first = deepcopy(task(run, 4))
    ranking = SCHOOLS + ["Unmatched"]
    for i in [1, 2, 3]:
        submit(run, i, ranking)
        assert task(run, 4) == first
        assert run.snapshot(f"group-1-applicant-{i}")["items"] == []
    backend = run.backends[f"{name}-g1-r1"]
    real_apply = backend.apply

    def lose_ack(operation):
        real_apply(operation)
        raise RuntimeError("lost matching acknowledgement")

    monkeypatch.setattr(backend, "apply", lose_ack)
    try:
        with pytest.raises(RuntimeError, match="lost matching"):
            run.submit("group-1-applicant-4", first["id"], {"ranking": ranking})
        saved = deepcopy(backend.snapshot("group-1/round-1").state)
        assert saved["ledger"]["closed"]
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        run.submit("group-1-applicant-4", first["id"], {"ranking": ranking})
        assert run.backends[f"{name}-g1-r1"].snapshot("group-1/round-1").state == saved
        assert task(run, 4)["step"] == "g1-r1-feedback"
    finally:
        run.close()


@pytest.mark.parametrize("name", ["deferred-acceptance", "serial-dictatorship"])
def test_matching_model_receives_own_values_and_literal_rank_answer(name, tmp_path):
    parameters = {"values_1": [911, 912, 913, 914], "values_4": [841, 842, 843, 844]}
    ranking = ["East", "North", "South", "Unmatched"]
    experiment = route_ai_players(
        load_template(name).expand(parameters),
        count=1,
        model="test",
        service="test",
        parameters={
            "canned_response": {
                "ranking": json.dumps(ranking),
                "acknowledge": "Continue",
            }
        },
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        for i in [1, 2, 3]:
            submit(run, i, SCHOOLS + ["Unmatched"])
        decision = next(
            i
            for i in run.store.items(run.instance_id, step_name="g1-r1-rank")
            if i["participant_id"] == "group-1-applicant-4"
        )
        assert run.advance_automatic()
        assert run.store.item_answers(decision["id"]) == {"ranking": ranking}
        result = next((tmp_path / "run/results").glob(decision["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        assert "North: 841" in prompt and "Unmatched: 844" in prompt
        assert "911" not in prompt and "914" not in prompt
        assert "Your assignment:" not in prompt
        assert run.advance_automatic()
    finally:
        run.close()


@pytest.mark.parametrize(
    "name,key",
    [
        ("deferred-acceptance", "priority_north"),
        ("serial-dictatorship", "priority_order"),
    ],
)
def test_duplicate_priorities_are_rejected_before_matching(name, key):
    with pytest.raises(ValueError, match="exactly once"):
        load_template(name).expand({key: [PEOPLE[0]] * 4})
