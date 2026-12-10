"""Search advancement and sealed contest settlement use the shared state runtime."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json

import pytest

from edsl.workflows.live import LiveWorkflow
from edsl.workflows.templates import load_template, route_ai_players


def task(run, participant):
    return run.snapshot(participant)["items"][0]


def submit(run, participant, answers):
    item = task(run, participant)
    run.submit(participant, item["id"], answers)
    return item


@pytest.mark.parametrize("name", ["sequential-search", "tullock-contest"])
def test_committed_draw_recovers_without_recharging_or_rerolling(
    name, tmp_path, monkeypatch
):
    experiment = load_template(name).expand()
    run = LiveWorkflow(experiment, tmp_path / "run")
    if name == "tullock-contest":
        for i in [1, 2]:
            submit(
                run, f"group-1-player-{i}", {"allocation": {"Effort": 5, "Keep": 15}}
            )
        actor = "group-1-player-3"
        answers = {"allocation": {"Effort": 5, "Keep": 15}}
        state_id = "contest-g1-r1"
    else:
        actor = "group-1-player"
        answers = {"action": "Continue"}
        state_id = "search-g1-r1"
    item = task(run, actor)
    frozen = deepcopy(run.store.rendered_item(item["id"]))
    backend = run.backends[state_id]
    apply = backend.apply

    def lose_ack(operation):
        apply(operation)
        raise RuntimeError("lost draw acknowledgement")

    monkeypatch.setattr(backend, "apply", lose_ack)
    try:
        with pytest.raises(RuntimeError, match="lost draw"):
            run.submit(actor, item["id"], answers)
        saved = deepcopy(backend.snapshot("group-1/round-1").state)
        if name == "sequential-search":
            assert saved["ledger"]["cost"] == 5
            assert saved["ledger"]["index"] == len(saved["ledger"]["seen"]) == 2
        else:
            assert saved["ledger"]["closed"]
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        assert run.backends[state_id].snapshot("group-1/round-1").state == saved
        assert run.store.rendered_item(item["id"]) == frozen
        run.submit(actor, item["id"], answers)
        assert run.backends[state_id].snapshot("group-1/round-1").state == saved
        next_item = task(run, actor)
        if name == "sequential-search":
            assert next_item["step"] == "g1-r1-draw-2"
            assert (
                f'Current offer: {saved["ledger"]["offer"]}.'
                in next_item["questions"][0]["question_text"]
            )
            submit(run, actor, {"action": "Accept"})
            final = run.backends[state_id].snapshot("group-1/round-1").state["ledger"]
            assert final["payoff"] == max(saved["ledger"]["seen"]) - 5
            assert final["seen"] == saved["ledger"]["seen"]
        else:
            assert next_item["step"] == "g1-r1-feedback"
    finally:
        run.close()


def test_contest_seals_effort_and_conserves_accounts_under_concurrent_submissions(
    tmp_path,
):
    experiment = load_template("tullock-contest").expand({"groups": 2})
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        items = {a.name: deepcopy(task(run, a.name)) for a in experiment.agents}
        submit(run, "group-1-player-1", {"allocation": {"Effort": 1, "Keep": 19}})
        assert run.snapshot("group-1-player-1")["items"] == []
        assert task(run, "group-1-player-2") == items["group-1-player-2"]
        assert task(run, "group-2-player-1") == items["group-2-player-1"]
        before = (
            run.backends["contest-g1-r1"].snapshot("group-1/round-1").state["ledger"]
        )
        assert before["winner"] is None and before["ticket"] is None

        def send(name):
            effort = int(name[-1])
            run.submit(
                name,
                items[name]["id"],
                {"allocation": {"Effort": effort, "Keep": 20 - effort}},
            )

        remaining = [n for n in items if n != "group-1-player-1"]
        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(send, remaining))
        for g in [1, 2]:
            backend = run.backends[f"contest-g{g}-r1"]
            state = deepcopy(backend.snapshot(f"group-{g}/round-1").state)
            ledger = state["ledger"]
            assert sum(ledger["payoffs"].values()) == 3 * 20 - 6 + 40
            assert sorted(
                ledger["payoffs"][slot] - (20 - effort)
                for slot, effort in ledger["investments"].items()
            ) == [0, 0, 40]
            assert ledger["closed"]
            send(f"group-{g}-player-2")
            assert backend.snapshot(f"group-{g}/round-1").state == state
            feedback = task(run, f"group-{g}-player-2")
            view = run.store.rendered_item(feedback["id"])["shared_state"]["ledger"]
            assert set(view) == {"investments", "winner", "payoff", "closed"}
            assert view["payoff"] == ledger["payoffs"]["Player 2"]
    finally:
        run.close()


@pytest.mark.parametrize("name", ["sequential-search", "tullock-contest"])
def test_test_model_receives_same_rules_and_only_available_information(name, tmp_path):
    experiment = load_template(name).expand()
    replies = (
        {"action": "Accept", "acknowledge": "Continue"}
        if name == "sequential-search"
        else {
            "allocation": json.dumps({"Effort": 5, "Keep": 15}),
            "acknowledge": "Continue",
        }
    )
    experiment = route_ai_players(
        experiment,
        count=1,
        model="test",
        service="test",
        parameters={"canned_response": replies},
    )
    actor = "group-1-player" if name == "sequential-search" else "group-1-player-3"
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        if name == "tullock-contest":
            for i in [1, 2]:
                submit(
                    run,
                    f"group-1-player-{i}",
                    {"allocation": {"Effort": 7, "Keep": 13}},
                )
        decision = next(
            i
            for i in run.store.items(run.instance_id)
            if i["participant_id"] == actor and i["status"] in {"ready", "in_progress"}
        )
        assert run.advance_automatic()
        result = next((tmp_path / "run/results").glob(decision["id"] + "-*.json"))
        prompt = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        if name == "sequential-search":
            assert "Current offer:" in prompt and "Recall is allowed" in prompt
            assert "offer-2" not in prompt and "Future offers:" not in prompt
            assert run.store.item_answers(decision["id"]) == {"action": "Accept"}
        else:
            assert "your effort divided by total effort" in prompt
            assert "Player 1 spent 7" not in prompt and "Winner:" not in prompt
            assert run.store.item_answers(decision["id"]) == {
                "allocation": {"Effort": 5, "Keep": 15}
            }
        assert run.advance_automatic()
    finally:
        run.close()
