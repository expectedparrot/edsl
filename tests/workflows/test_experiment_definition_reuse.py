"""Repeated definition checks stay bounded without hiding later mutation."""

from dataclasses import replace

import pytest
from test_experiment_backend import inventory_game

from edsl.sharedstate import SharedState
from edsl.workflows import experiment as module


def test_validate_checks_each_shared_definition_once_per_call(monkeypatch):
    experiment = inventory_game()
    actual = module.definition_fingerprint
    calls = []

    def count(value):
        calls.append(value)
        return actual(value)

    monkeypatch.setattr(module, "definition_fingerprint", count)
    definitions = [s.definition for s in experiment.states]
    definitions += [
        op.definition
        for step in experiment.workflow.steps
        for op in (*step.reads, *step.writes)
    ]
    unique = len({id(d) for d in definitions})
    experiment.validate()
    assert len(calls) == unique
    experiment.validate()
    assert len(calls) == unique * 2


def test_validation_rechecks_an_edited_later_operation():
    experiment = inventory_game()
    experiment.validate()
    step = experiment.workflow.steps[-1]
    write = step.writes[0]
    machine = write.definition.machines["stock"]
    changed = replace(machine, constants={"unexpected": True})
    replacement = replace(write, definition=SharedState(stock=changed))
    experiment.workflow = replace(
        experiment.workflow,
        steps=(*experiment.workflow.steps[:-1], replace(step, writes=(replacement,))),
    )
    with pytest.raises(ValueError, match="different state definition"):
        experiment.validate()


def test_runner_does_not_conflate_boolean_and_integer_edits(tmp_path):
    experiment = inventory_game()
    experiment.metadata["treatment"] = True
    with experiment.runner() as runner:
        runner.experiment.metadata["treatment"] = 1
        with pytest.raises(ValueError, match="changed after preparing"):
            runner.run(tmp_path / "run")
    assert not (tmp_path / "run").exists()
