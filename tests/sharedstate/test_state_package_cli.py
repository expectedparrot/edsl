"""ep state commands on SharedStateMap packages: create, --ref, and diff."""

import json

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.sharedstate import (
    Command,
    Machine,
    SharedState,
    SharedStateMap,
    StateType,
    arg,
    assign,
    field,
    state_field,
)


def counter(view_name="count", step=1):
    return Machine(
        name="ClickCounter",
        constants={},
        fields={"count": state_field(StateType.integer(), 0)},
        commands={"click": Command({}, (assign("count", field("count") + step),))},
        view={view_name: field("count")},
    )


def run(*args):
    result = CliRunner().invoke(app, list(args))
    return result, json.loads(result.output)


@pytest.fixture
def package(tmp_path):
    machine_path = tmp_path / "machine.json"
    machine_path.write_text(json.dumps(counter().to_dict()))
    path = tmp_path / "counter.ep"
    result, envelope = run(
        "state", "create", "--machine", str(machine_path), "--state-id", "clicks-v1",
        "--description", "Clicks", "--save", str(path),
    )
    assert result.exit_code == 0, result.output
    return path, envelope["data"]


def save_revision(path, machine, **metadata):
    loaded = SharedStateMap.git.load(path, sync_coop=False)
    updated = SharedStateMap(
        SharedState(**{loaded.machine_name: machine}),
        state_id=metadata.get("state_id", loaded.state_id),
        description=metadata.get("description", loaded.description),
    )
    return updated.git.save(path, message="revise", sync_coop=False)


def test_create_writes_a_package_with_a_snake_case_handle(package):
    path, data = package
    assert data["state_id"] == "clicks-v1"
    assert data["description"] == "Clicks"
    assert data["machine_name"] == "click_counter"
    assert data["commit"] and data["saved"]["format"] == "ep"
    loaded = SharedStateMap.git.load(path, sync_coop=False)
    assert loaded.machine.to_dict() == counter().to_dict()


def test_create_takes_a_handle_name_and_refuses_to_overwrite(tmp_path, package):
    path, _ = package
    machine_path = tmp_path / "machine.json"
    result, envelope = run(
        "state", "create", "--machine", str(machine_path), "--state-id", "x", "--save", str(path)
    )
    assert result.exit_code != 0
    assert envelope["error"]["code"] == "FILE_EXISTS"

    other = tmp_path / "other.ep"
    result, envelope = run(
        "state", "create", "--machine", str(machine_path), "--state-id", "x",
        "--name", "clicks", "--save", str(other),
    )
    assert envelope["data"]["machine_name"] == "clicks"


def test_create_rejects_a_state_map_as_the_machine(tmp_path):
    state_map_path = tmp_path / "map.json"
    state_map_path.write_text(json.dumps(SharedStateMap.example().to_dict()))
    result, envelope = run(
        "state", "create", "--machine", str(state_map_path), "--state-id", "x",
        "--save", str(tmp_path / "x.ep"),
    )
    assert result.exit_code != 0
    assert "not a SharedStateMap" in envelope["error"]["message"]


def test_validate_inspect_and_simulate_read_packages_at_a_ref(tmp_path, package):
    path, created = package
    save_revision(path, counter(step=5))

    _, validated = run("state", "validate", "--file", str(path))
    assert validated["data"]["valid"] and validated["data"]["state_id"] == "clicks-v1"
    assert validated["data"]["commit"] != created["commit"]

    _, inspected = run("state", "inspect", "--file", str(path), "--ref", created["commit"])
    assert inspected["data"]["commit"] == created["commit"]
    assert inspected["data"]["definition_hash"] == created["definition_hash"]

    transitions = tmp_path / "t.json"
    transitions.write_text(json.dumps([{"command": "click", "inputs": {}}]))
    _, old = run("state", "simulate", "--file", str(path), "--ref", "HEAD~1", "--transitions", str(transitions))
    _, new = run("state", "simulate", "--file", str(path), "--transitions", str(transitions))
    assert old["data"]["final_state"] == {"count": 1}
    assert new["data"]["final_state"] == {"count": 5}


def test_state_map_json_is_accepted_and_ref_needs_a_package(tmp_path):
    state_map_path = tmp_path / "map.json"
    state_map_path.write_text(json.dumps(SharedStateMap.example().to_dict()))
    _, envelope = run("state", "validate", "--file", str(state_map_path))
    assert envelope["data"]["state_id"] == "example-counter"

    result, envelope = run("state", "validate", "--file", str(state_map_path), "--ref", "HEAD")
    assert result.exit_code != 0
    assert envelope["error"]["code"] == "USAGE_ERROR"


def test_diff_between_revisions_reports_what_changed(package):
    path, _ = package
    save_revision(path, counter(view_name="clicks", step=2), description="Clicks, doubled")

    result, envelope = run("state", "diff", str(path))
    assert result.exit_code == 0, result.output
    data = envelope["data"]
    assert data["definition_changed"] is True
    assert data["view"] == {"added": ["clicks"], "removed": ["count"], "changed": []}
    assert data["commands"]["changed"] == ["click"]
    assert data["fields"] == {"added": [], "removed": [], "changed": []}
    assert data["metadata"] == {"description": {"before": "Clicks", "after": "Clicks, doubled"}}
    assert "new state_id" in data["note"]


def test_diff_with_no_definition_change_and_a_new_state_id(package):
    path, created = package
    save_revision(path, counter(), state_id="clicks-v2")
    _, envelope = run("state", "diff", str(path), "--from", created["commit"], "--to", "HEAD")
    data = envelope["data"]
    assert data["metadata"]["state_id"] == {"before": "clicks-v1", "after": "clicks-v2"}
    assert data["definition_changed"] is False
    assert "note" not in data


def test_diff_between_files_reports_field_details(tmp_path, package):
    path, _ = package
    changed = counter().to_dict()
    changed["fields"]["count"]["initial"] = 10
    other = tmp_path / "other.json"
    other.write_text(json.dumps(changed))

    _, envelope = run("state", "diff", str(path), str(other))
    data = envelope["data"]
    assert data["fields"]["changed"] == ["count"]
    assert data["field_changes"] == {"count": ["initial"]}
    assert data["before"]["definition_hash"] != data["after"]["definition_hash"]


def test_diff_of_revisions_needs_a_package(tmp_path):
    machine_path = tmp_path / "machine.json"
    machine_path.write_text(json.dumps(counter().to_dict()))
    result, envelope = run("state", "diff", str(machine_path))
    assert result.exit_code != 0
    assert envelope["error"]["code"] == "USAGE_ERROR"


def test_diff_preserves_numeric_types_and_package_identity(tmp_path, package):
    path, created = package
    _, envelope = run("state", "diff", str(tmp_path / "machine.json"), str(path))
    assert envelope["data"]["after"]["definition_hash"] == created["definition_hash"]
    assert not envelope["data"]["definition_changed"]

    for initial in (1, 1.0):
        machine = counter()
        machine.fields["count"] = state_field(StateType.number(), initial)
        save_revision(path, machine)
    _, envelope = run("state", "diff", str(path))
    data = envelope["data"]
    assert data["definition_changed"] and "state_id" in data["note"]
    assert data["field_changes"] == {"count": ["initial"]}
