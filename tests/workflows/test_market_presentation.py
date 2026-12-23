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


@pytest.mark.parametrize("question_type", ["free_text", "numerical", "checkbox"])
def test_market_rejects_incompatible_action_answer_types(question_type):
    from edsl import QuestionCheckBox, QuestionFreeText, QuestionNumerical
    from edsl.workflows.experiment import WorkflowExperiment
    from edsl.workflows.market_presentation import validate_presentation

    exp = experiment()
    config = market_presentation(exp)
    definition = exp.to_dict()
    question_class = {
        "free_text": QuestionFreeText,
        "numerical": QuestionNumerical,
        "checkbox": QuestionCheckBox,
    }[question_type]
    options = (
        {"question_options": ["Buy", "Sell", "Cancel", "Finish"]}
        if question_type == "checkbox"
        else {}
    )
    replacement = question_class(
        question_name="action", question_text="Choose an action.", **options
    ).to_dict()
    step = next(s for s in definition["workflow"]["steps"] if "action" in s["name"])
    step["survey"]["questions"][0] = replacement
    changed = WorkflowExperiment.from_dict(definition)
    with pytest.raises(ValueError, match="Trading requires"):
        validate_presentation(changed, config)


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


def test_arrival_acknowledgements_do_not_read_or_show_future_market_accounts(tmp_path):
    from edsl.workflows.readiness import add_readiness

    base = experiment(period_seconds=180)
    assert market_presentation(base)["version"] == 1
    exp, _ = add_readiness(base, name="arrival")
    config = market_presentation(exp)
    assert config["version"] == 2
    run = LiveWorkflow(exp, tmp_path, presentation=config)
    try:
        for number in range(1, 5):
            view = run.snapshot(person(number))
            assert view["acknowledgement"] == {"watching": False}
            assert "market" not in view
            send(run, number, {"ready": "Ready"})
            if number < 4:
                waiting = run.snapshot(person(number))
                assert waiting["acknowledgement"] == {"watching": True}
                assert "market" not in waiting and not waiting["items"]
        view = run.snapshot(person(1))
        assert "acknowledgement" not in view
        assert view["market"]["phase"] == "ready"
        assert view["market"]["values"]["cash"] == 100
        ready(run)
        assert run.snapshot(person(1))["market"]["phase"] == "trade"
    finally:
        run.close()


def test_acknowledgement_bindings_are_versioned_and_cannot_hide_market_actions():
    from edsl.workflows.market_presentation import validate_presentation
    from edsl.workflows.readiness import add_readiness

    exp, receipt = add_readiness(experiment(), name="arrival")
    config = market_presentation(exp)
    old = {**config, "version": 1}
    with pytest.raises(ValueError, match="acknowledgement"):
        validate_presentation(exp, old)
    bad = deepcopy(config)
    arrival = receipt["ready_steps"][0]["step"]
    bad["steps"][arrival]["target"] = "accounts"
    with pytest.raises(ValueError, match="acknowledgement"):
        validate_presentation(exp, bad)
    bad = deepcopy(config)
    trade = next(
        name for name, spec in bad["steps"].items() if spec["phase"] == "trade"
    )
    bad["steps"][trade] = {"phase": "acknowledgement"}
    with pytest.raises(ValueError, match="acknowledgement"):
        validate_presentation(exp, bad)
