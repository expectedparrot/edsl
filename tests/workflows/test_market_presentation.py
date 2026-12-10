"""Presentation never changes the pinned rules or leaks unassigned state."""

from copy import deepcopy
import json

import pytest

from edsl.workflows.live import LiveWorkflow
from edsl.workflows.market_presentation import market_presentation
from test_continuous_asset_template import experiment, ready, act, task, person, send


def test_market_projection_watch_and_resume(tmp_path):
    exp = experiment(period_seconds=180)
    config = market_presentation(exp)
    original = exp.to_dict()
    run = LiveWorkflow(exp, tmp_path, presentation=config)
    try:
        token = run.tokens[person(1)]
        ready(run)
        act(run, 2, "Sell", 40)
        panel = run.snapshot(person(1))["market"]
        assert panel["values"]["asks"][0]["price"] == 40
        before = panel["values"]["cash"]
        act(run, 1, "Buy", 50)
        snapshot = run.snapshot(person(1))
        assert snapshot["market"]["values"]["cash"] == before - 40
        assert snapshot["market"]["values"]["your_order"] == []
        current = snapshot["items"][0]
        evidence = run.store.observation(current["id"], current["observation"]["id"])
        assert evidence["display"]["market"] == snapshot["market"]
        assert (
            not {"accounts", "seed", "dividends"} & snapshot["market"]["values"].keys()
        )
        act(run, 1, "Finish")
        assert run.snapshot(person(1))["market"]["watching"] is True
        act(run, 4, "Sell", 30)
        assert run.snapshot(person(1))["market"]["values"]["asks"][0]["price"] == 30
        assert run.snapshot(person(4))["market"]["values"]["your_order"]
        assert run.snapshot(person(1))["market"]["values"]["your_order"] == []
    finally:
        run.close()
    run = LiveWorkflow(exp, tmp_path, resume=True, presentation=config)
    try:
        assert run.tokens[person(1)] == token
        assert run.snapshot(person(1))["market"]["values"]["cash"] == before - 40
        assert exp.to_dict() == original
        assert json.loads((tmp_path / "experiment.json").read_text()) == original
    finally:
        run.close()


def test_market_rejects_bad_bindings_before_run(tmp_path):
    exp = experiment()
    config = market_presentation(exp)
    bad = deepcopy(config)
    next(iter(bad["steps"].values()))["target"] = "accounts"
    with pytest.raises(ValueError, match="binding"):
        LiveWorkflow(exp, tmp_path, presentation=bad)
    assert not (tmp_path / "experiment.json").exists()


def test_settlement_panel_is_frozen_while_others_continue(tmp_path):
    exp = experiment(period_seconds=180)
    run = LiveWorkflow(exp, tmp_path, presentation=market_presentation(exp))
    try:
        ready(run)
        for i in range(1, 5):
            act(run, i, "Finish")
        closing = run.snapshot(person(1))["market"]["values"]
        assert closing["last_dividend"] == 10
        assert closing["cash"] == 110
        send(run, 1, {"acknowledge": "Continue"})
        assert run.snapshot(person(1))["market"]["values"] == closing
        for i in range(2, 5):
            send(run, i, {"acknowledge": "Continue"})
        assert run.snapshot(person(1))["market"]["phase"] == "ready"
        assert run.snapshot(person(1))["market"]["period"] == 2
        ready(run)
        for i in range(1, 5):
            act(run, i, "Finish")
        send(run, 1, {"acknowledge": "Continue"})
        final = run.snapshot(person(1))
        assert final["status"] == "completed"
        assert final["market"]["values"]["cash"] == 120
        assert final["market"]["values"]["remaining_value"] == 0
    finally:
        run.close()
