"""Practice uses the real mechanism, isolated state and durable checked answers."""

from copy import deepcopy
import json

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.workflows import WorkflowExperiment
from edsl.workflows.live import LiveWorkflow, create_live_app
from edsl.workflows.practice import load_tutorial
from edsl.workflows.templates import load_template


ANSWERS = [
    {"start": "Start practice"},
    {"action": "Buy", "price": 50},
    {"action": "Buy", "price": 20},
    {"action": "Cancel"},
    {"action": "Sell", "price": 70},
    {"action": "Finish"},
    {"payment": 30},
    {"trade_price": "40 tokens", "finish_meaning": "Ends my trading for this period"},
]


def market(run):
    return run.backends["asset-practice"].snapshot("practice").state["ledger"]["market"]


def item(run):
    while run.advance_automatic():
        pass
    return run.snapshot("learner")["items"][0]


def send(run, answers):
    task = item(run)
    run.submit("learner", task["id"], answers, observation_id=task["observation"]["id"])
    return task


def test_practice_retains_native_market_commands():
    practice = load_tutorial("asset-market")
    source = load_template("continuous-asset-market").expand(
        {"rounds": 1, "action_limit": 6}
    )
    actual = practice.states[0].definition.machines["ledger"].to_dict()
    expected = source.states[0].definition.machines["ledger"].to_dict()
    for key in ["commands", "fields", "view", "complete_when"]:
        assert actual[key] == expected[key]
    assert (
        WorkflowExperiment.from_dict(practice.to_dict()).to_dict() == practice.to_dict()
    )


def test_end_to_end_accounting_restart_and_isolation(tmp_path):
    exp = load_tutorial("asset-market")
    run = LiveWorkflow(exp, tmp_path / "one")
    other = LiveWorkflow(exp, tmp_path / "two")
    try:
        send(run, ANSWERS[0])
        buy = item(run)
        before = deepcopy(market(run))
        with pytest.raises(ValueError, match="limit of 50"):
            run.submit(
                "learner",
                buy["id"],
                {"action": "Buy", "price": 35},
                observation_id=buy["observation"]["id"],
            )
        assert run.store.submission_intent(buy["id"]) is None
        assert market(run) == before
        accepted = send(run, ANSWERS[1])
        assert market(run)["accounts"]["Trader 1"]["cash"] == 460
        assert market(run)["accounts"]["Trader 1"]["inventory"] == 4
        run.submit(
            "learner",
            accepted["id"],
            ANSWERS[1],
            observation_id=accepted["observation"]["id"],
        )
        assert len(market(run)["trades"]) == 1
        send(run, ANSWERS[2])
        token = run.tokens["learner"]
        run.close()
        run = LiveWorkflow(exp, tmp_path / "one", resume=True)
        assert run.tokens["learner"] == token
        assert item(run)["step"] == "cancel"
        assert any(
            o["status"] == "open" and o["price"] == 20 for o in market(run)["orders"]
        )
        for answers in ANSWERS[3:6]:
            send(run, answers)
        dividend = item(run)
        assert dividend["step"] == "dividend"
        state = market(run)
        assert state["closed"]
        assert state["accounts"]["Trader 1"] == {
            "cash": 560,
            "inventory": 3,
            "dividends_received": 30,
        }
        assert [t["price"] for t in state["trades"]] == [40, 70]
        assert all(o["status"] != "open" for o in state["orders"])
        assert sum(a["cash"] for a in state["accounts"].values()) == 2120
        assert sum(a["inventory"] for a in state["accounts"].values()) == 12
        send(run, ANSWERS[6])
        quiz = item(run)
        with pytest.raises(ValueError, match="older resting order"):
            send(run, {**ANSWERS[7], "trade_price": "50 tokens"})
        assert run.store.submission_intent(quiz["id"]) is None
        send(run, ANSWERS[7])
        assert run.snapshot("learner")["status"] == "completed"
        assert run.store.instance_status(run.instance_id) == "completed"
        assert not (run.root / "results").exists()
        assert market(other)["accounts"]["Trader 1"]["cash"] == 500
        assert market(other)["orders"] == []
    finally:
        run.close()
        other.close()


def test_api_rejects_wrong_answers_and_does_not_disclose_answer_key(tmp_path):
    run = LiveWorkflow(load_tutorial("asset-market"), tmp_path)
    try:
        client = TestClient(create_live_app(run))
        response = client.get("/join/" + run.tokens["learner"])
        assert response.status_code == 200 and "Practice room" in response.text
        snapshot = client.get("/api/state").json()
        assert "answer_key" not in json.dumps(snapshot)
        assert "initial_accounts" not in json.dumps(snapshot)
        assert "seed" not in json.dumps(snapshot)
        blocked = next(
            i for i in run.store.items(run.instance_id) if i["step_name"] == "check"
        )
        assert (
            client.post(
                "/api/items/" + blocked["id"] + "/submit",
                json={"answers": ANSWERS[7]},
                headers={"X-EDSL-Submit": "1"},
            ).status_code
            == 409
        )
        send(run, ANSWERS[0])
        buy = item(run)
        response = client.post(
            "/api/items/" + buy["id"] + "/submit",
            json={
                "answers": {"action": "Sell", "price": 50},
                "observation_id": buy["observation"]["id"],
            },
            headers={"X-EDSL-Submit": "1"},
        )
        assert response.status_code == 409 and "Choose Buy" in response.json()["detail"]
        assert run.store.submission_intent(buy["id"]) is None
    finally:
        run.close()


@pytest.mark.parametrize("mutation", ["url", "card", "key", "expected", "learner"])
def test_invalid_practice_data_fails_before_execution(mutation):
    data = load_tutorial("asset-market").to_dict()
    if mutation == "url":
        data["metadata"]["guided_practice"]["return_url"] = "javascript:alert(1)"
    elif mutation == "card":
        data["workflow"]["steps"][0]["metadata"]["practice_card"]["number"] = 8
    elif mutation == "key":
        data["workflow"]["steps"][2]["metadata"]["response_contracts"][0]["answers"][
            "missing"
        ] = 1
    elif mutation == "expected":
        data["workflow"]["steps"][2]["metadata"]["response_contracts"][0]["answers"][
            "action"
        ] = "Invented"
    else:
        data["agents"][1]["traits"]["controller"] = "human"
    with pytest.raises(ValueError):
        WorkflowExperiment.from_dict(data)


def test_cli_builds_tutorial_as_data(tmp_path):
    path = tmp_path / "practice.json"
    result = CliRunner().invoke(
        app,
        [
            "orchestration",
            "tutorial",
            "--output",
            str(path),
            "--return-url",
            "http://127.0.0.1:8768/",
        ],
    )
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)
    assert receipt["status"] == "ok" and not receipt["warnings"]
    assert receipt["data"]["lessons"] == 8
    exp = WorkflowExperiment.load(path)
    assert exp.metadata["guided_practice"]["return_url"] == "http://127.0.0.1:8768/"
