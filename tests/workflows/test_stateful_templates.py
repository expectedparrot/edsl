"""Cross-participant accounting, budget integration, and interruption recovery."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json

import pytest

from edsl import Agent, Model, QuestionBudget
from edsl.workflows.live import LiveWorkflow, validate_answers
from edsl.workflows.structured import AllocationVector
from edsl.workflows.templates import load_template, route_ai_players, _Expander


def submit(run, participant, answers):
    task = run.snapshot(participant)["items"][0]
    run.submit(participant, task["id"], answers)
    return task


def state(run, state_id="resource-ledger", group="group-1"):
    return run.backends[state_id].snapshot(group).state["ledger"]


@pytest.mark.parametrize(
    "response",
    [
        [2, 3],
        {"A": 2, "B": 3},
        [{"A": 2}, {"B": 3}],
        [{"B": 3}, {"A": 2}],
    ],
)
def test_budget_browser_and_model_formats_share_one_canonical_answer(response):
    q = QuestionBudget(
        question_name="points",
        question_text="Allocate",
        question_options=["A", "B"],
        budget_sum=5,
    )
    assert validate_answers(q.to_survey(), {"points": response}) == {
        "points": {"A": 2, "B": 3}
    }


@pytest.mark.parametrize(
    "response",
    [
        [True, 0],
        [float("nan"), 0],
        [float("inf"), 0],
        [-1, 6],
        [3, 3],
        [{"A": 2}, {"A": 3}],
        {"A": 5},
        {"A": 1, "B": 1, "self": 1},
    ],
)
def test_budget_rejects_bad_values_targets_and_excess(response):
    q = QuestionBudget(
        question_name="points",
        question_text="Allocate",
        question_options=["A", "B"],
        budget_sum=5,
        permissive=True,
    )
    with pytest.raises(ValueError):
        validate_answers(q.to_survey(), {"points": response})
    with pytest.raises(ValueError):
        AllocationVector("points", "Allocate", ["A", "B"], 5, exact=False).validate(
            {"points": response}
        )


def test_whole_number_allocation_roundtrips_and_canonicalizes_validated_budget():
    contract = AllocationVector("points", "Allocate", ["A", "B"], 5, whole_numbers=True)
    assert AllocationVector.from_dict(contract.to_dict()) == contract
    answers = validate_answers(contract.survey(), {"points": [2, 3]})
    normalized = contract.normalize(answers)
    assert normalized == {"points": {"A": 2, "B": 3}}
    assert all(type(value) is int for value in normalized["points"].values())
    assert "Use whole numbers" in contract.survey().questions[0].question_text
    contract.validate(normalized)
    with pytest.raises(ValueError, match="whole numbers"):
        contract.normalize({"points": {"A": 2.5, "B": 2.5}})
    with pytest.raises(ValueError, match="whole numbers"):
        contract.validate({"points": {"A": 2.5, "B": 2.5}})
    with pytest.raises(ValueError, match="must be boolean"):
        AllocationVector.from_dict({**contract.to_dict(), "whole_numbers": "true"})
    # Existing divisible-allocation protocols retain their original behavior.
    divisible = AllocationVector("points", "Allocate", ["A", "B"], 5)
    assert "whole_numbers" not in divisible.to_dict()
    divisible.validate({"points": {"A": 2.5, "B": 2.5}})


def test_native_state_references_survive_template_expansion():
    assert _Expander().expand({"$answer": "q${r}"}, {"r": 2}) == {"$answer": "q2"}
    assert _Expander().expand({"$current": ["agent", "slot"]}, {}) == {
        "$current": ["agent", "slot"]
    }


def test_concurrent_requests_are_conserved_isolated_and_retry_safe(tmp_path):
    experiment = load_template("common-pool-resource").expand(
        {"groups": 2, "rounds": 1}
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        items = {a.name: run.snapshot(a.name)["items"][0] for a in experiment.agents}

        def send(name):
            amount = 20 if name.startswith("group-1-") else 5
            run.submit(name, items[name]["id"], {"request": amount})

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(send, items))
        first, second = deepcopy(state(run)), deepcopy(state(run, group="group-2"))
        assert sum(first["last_allocations"].values()) == first["last_stock"] == 40
        assert first["stock"] == 0
        assert second["stock"] == 30
        assert sum(second["last_allocations"].values()) == 20
        # A network retry cannot consume the shared resource twice.
        send("group-1-player-1")
        assert state(run) == first
        with pytest.raises(ValueError, match="different content"):
            run.submit(
                "group-1-player-1", items["group-1-player-1"]["id"], {"request": 5}
            )
        assert state(run) == first
        assert state(run, group="group-2") == second
    finally:
        run.close()


def test_resource_lost_acknowledgement_recovers_exactly_once(tmp_path, monkeypatch):
    experiment = load_template("common-pool-resource").expand({"rounds": 2})
    run = LiveWorkflow(experiment, tmp_path / "run")
    for i in range(1, 4):
        submit(run, f"group-1-player-{i}", {"request": 5})
    last = run.snapshot("group-1-player-4")["items"][0]
    backend = run.backends["resource-ledger"]
    real_apply = backend.apply

    def lose_ack(operation):
        real_apply(operation)
        raise RuntimeError("lost acknowledgement")

    monkeypatch.setattr(backend, "apply", lose_ack)
    try:
        with pytest.raises(RuntimeError, match="lost acknowledgement"):
            run.submit("group-1-player-4", last["id"], {"request": 5})
        assert state(run)["stock"] == 30
        assert state(run)["round"] == 2
        assert run.store.item(last["id"])["status"] == "committing"
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        assert state(run)["stock"] == 30
        assert state(run)["cumulative"] == {f"Player {i}": 10 for i in range(1, 5)}
        assert run.store.item(last["id"])["status"] == "completed"
        for i in range(1, 5):
            submit(run, f"group-1-player-{i}", {"acknowledge": "Continue"})
        for i in range(1, 5):
            task = run.snapshot(f"group-1-player-{i}")["items"][0]
            assert (
                "shared resource contains 30" in task["questions"][0]["question_text"]
            )
            run.submit(f"group-1-player-{i}", task["id"], {"request": 5})
        assert state(run)["stock"] == 15
        assert state(run)["cumulative"] == {f"Player {i}": 20 for i in range(1, 5)}
    finally:
        run.close()


def test_punishment_seals_actions_and_freezes_revealed_contributions(tmp_path):
    experiment = load_template("public-goods-punishment").expand({"rounds": 1})
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        for i, amount in enumerate([0, 10, 10, 10], 1):
            submit(run, f"group-1-player-{i}", {"contribution": amount})
            if i < 4:
                assert run.snapshot("group-1-player-1")["items"] == []
        tasks = {
            f"group-1-player-{i}": run.snapshot(f"group-1-player-{i}")["items"][0]
            for i in range(1, 5)
        }
        for task in tasks.values():
            assert "Player 1 contributed 0" in task["questions"][0]["question_text"]
        frozen = deepcopy(run.store.rendered_item(tasks["group-1-player-4"]["id"]))
        submit(
            run,
            "group-1-player-1",
            {"points": {"Player 2": 5, "Player 3": 0, "Player 4": 0}},
        )
        assert run.store.rendered_item(tasks["group-1-player-4"]["id"]) == frozen
        assert "punishments" not in json.dumps(run.snapshot("group-1-player-4"))
        before = deepcopy(state(run, "punishment-ledger"))
        bad_id = tasks["group-1-player-2"]["id"]
        with pytest.raises(ValueError):
            run.submit(
                "group-1-player-2",
                bad_id,
                {"points": {"Player 1": 3, "Player 3": 3, "Player 4": 0}},
            )
        assert run.store.submission_intent(bad_id) is None
        assert state(run, "punishment-ledger") == before
    finally:
        run.close()


def test_budget_test_model_output_is_accepted_by_native_workflow(tmp_path):
    """Exercise actual EDSL translation, not a manually guessed model answer."""
    experiment = load_template("public-goods-punishment").expand({"rounds": 1})
    experiment = route_ai_players(
        experiment,
        count=1,
        model="test",
        service="test",
        parameters={
            "canned_response": {
                "contribution": "10",
                "points": "[2, 0, 0]",
                "acknowledge": "Continue",
            }
        },
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        for i in range(1, 4):
            submit(run, f"group-1-player-{i}", {"contribution": 10})
        assert run.advance_automatic()
        for i in range(1, 4):
            submit(
                run,
                f"group-1-player-{i}",
                {"points": {f"Player {j}": 0 for j in range(1, 5) if j != i}},
            )
        assert run.advance_automatic()
        assert state(run, "punishment-ledger")["last_punishments"]["Player 4"] == {
            "Player 1": 2,
            "Player 2": 0,
            "Player 3": 0,
        }
        assert state(run, "punishment-ledger")["last_payoffs"] == {
            "Player 1": 14,
            "Player 2": 20,
            "Player 3": 20,
            "Player 4": 18,
        }
    finally:
        run.close()
