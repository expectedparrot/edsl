"""Shared workflow definitions are data references with strict legacy pin checks."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import sqlite3

import pytest

from edsl._data_contracts import definition_fingerprint
from edsl.workflows import HumanWorkflow, WorkflowExperiment
from edsl.workflows.live import LiveWorkflow
from edsl.workflows.live_example import public_goods_experiment
from edsl.workflows.templates import load_template
from edsl.sharedstate.model import step_to_dict, step_from_dict


def test_stateful_workflow_uses_one_definition_and_roundtrips_inline():
    exp = load_template("compensation-choice").expand({"task_count": 3})
    data = exp.workflow.to_dict()
    assert data["version"] == 5
    assert len(data["state_definitions"]) == 1
    refs = [
        op["definition"]
        for step in data["steps"]
        for op in step["reads"] + step["writes"]
    ]
    assert all(ref == {"$state_definition": "state_0"} for ref in refs)
    inline = exp.workflow.to_dict(inline=True)
    assert "state_definitions" not in inline
    assert inline["version"] == 2
    assert HumanWorkflow.from_dict(inline).to_dict() == data
    assert HumanWorkflow.from_dict(data).to_dict() == data
    assert len(json.dumps(data)) < len(json.dumps(inline)) / 10
    # Standalone reads remain self-contained, never dependent on a stale context.
    operation = exp.workflow.steps[1].reads[0]
    assert step_to_dict(operation)["definition"]["type"] == "shared_state_definition"
    assert step_to_dict(step_from_dict(step_to_dict(operation))) == step_to_dict(
        operation
    )


def test_serialization_tables_are_local_detached_and_reflect_native_edits():
    exp = public_goods_experiment(players=2, rounds=2)
    baseline = exp.workflow.to_dict()
    with ThreadPoolExecutor(max_workers=4) as pool:
        values = list(pool.map(lambda _: exp.workflow.to_dict(), range(8)))
    assert all(value == baseline for value in values)
    values[0]["state_definitions"]["state_0"]["machines"]["game"]["constants"][
        "endowment"
    ] = 12345
    assert exp.workflow.to_dict() == baseline
    first = next(step for step in exp.workflow.steps if step.reads)
    first.reads[0].definition.machines["game"].constants["endowment"] = 12345
    assert exp.workflow.to_dict() != baseline


@pytest.mark.parametrize(
    "mutation",
    [
        "missing-table",
        "unknown-reference",
        "extra-reference-key",
        "older-version",
        "invalid-definition",
    ],
)
def test_bad_tables_and_references_fail_before_running(mutation):
    data = public_goods_experiment().workflow.to_dict()
    operation = next(
        op for step in data["steps"] for op in step["reads"] + step["writes"]
    )
    if mutation == "missing-table":
        data.pop("state_definitions")
    elif mutation == "unknown-reference":
        operation["definition"] = {"$state_definition": "absent"}
    elif mutation == "extra-reference-key":
        operation["definition"]["extra"] = True
    elif mutation == "older-version":
        data["version"] = 4
    else:
        data["state_definitions"]["state_0"]["machines"]["game"]["fields"]["total"][
            "type"
        ]["op"] = "not-a-type"
    with pytest.raises((ValueError, TypeError, KeyError)):
        HumanWorkflow.from_dict(data)


def test_legacy_live_run_resumes_with_original_pins_and_rejects_changed_data(tmp_path):
    exp = public_goods_experiment(players=2, rounds=1)
    run = LiveWorkflow(exp, tmp_path)
    tokens = run.tokens.copy()
    run.close()
    legacy = exp.to_dict()
    legacy["workflow"] = exp.workflow.to_dict(inline=True)
    (tmp_path / "experiment.json").write_text(json.dumps(legacy))
    manifest = json.loads((tmp_path / "live.json").read_text())
    manifest["experiment_fingerprint"] = definition_fingerprint(legacy)
    (tmp_path / "live.json").write_text(json.dumps(manifest))
    with sqlite3.connect(tmp_path / "workflow.sqlite") as db:
        db.execute(
            "UPDATE workflow_instances SET definition=?",
            (json.dumps(legacy["workflow"]),),
        )
        db.execute(
            "UPDATE workflow_instance_contracts SET definition_hash=?",
            (definition_fingerprint(legacy["workflow"]),),
        )
    restored = LiveWorkflow(exp, tmp_path, resume=True)
    try:
        assert restored.tokens == tokens
        name = next(iter(tokens))
        item = restored.snapshot(name)["items"][0]
        restored.submit(name, item["id"], {"contribution": 4})
        assert restored.store.item(item["id"])["status"] == "completed"
        # Old source is retained. The schema upgrade is in memory, not a rewrite
        # that hides changes to the original persisted definition.
        assert json.loads((tmp_path / "experiment.json").read_text()) == legacy
        with sqlite3.connect(tmp_path / "workflow.sqlite") as db:
            altered = deepcopy(legacy["workflow"])
            altered["name"] = "tampered"
            db.execute(
                "UPDATE workflow_instances SET definition=?", (json.dumps(altered),)
            )
        with pytest.raises(ValueError, match="fingerprint"):
            restored.coordinator.reevaluate("experiment")
    finally:
        restored.close()
