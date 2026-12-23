"""SharedStateMap as a versioned, git-backed EDSL object."""

import json
from dataclasses import replace

import pytest

from edsl import QuestionNumerical, Survey
from edsl.base import Base
from edsl.sharedstate import (
    SQLiteStateBackend,
    SharedState,
    SharedStateMap,
    field,
    resolve_read,
    resolve_write,
)
from edsl.sharedstate.exceptions import SharedStateAuthoringError
from edsl.sharedstate.state_git import _validate_package
from edsl.sharedstate.steps import StepContext


def with_double_view(state_map: SharedStateMap) -> SharedState:
    machine = replace(
        state_map.machine,
        view={"count": field("count"), "double": field("count") + field("count")},
    )
    return SharedState(counter=machine)


# ---- the object -------------------------------------------------------------


def test_is_a_base_object_with_a_one_machine_example():
    state_map = SharedStateMap.example()
    assert isinstance(state_map, Base)
    assert state_map.machine_name == "counter"
    assert state_map.machine.name == "Counter"
    assert state_map.description == "A shared counter."


def test_round_trip_and_content_equality():
    state_map = SharedStateMap.example()
    data = state_map.to_dict()
    assert data["version"] == 2
    assert data["edsl_class_name"] == "SharedStateMap"
    restored = SharedStateMap.from_dict(json.loads(json.dumps(data)))
    assert restored == state_map
    assert restored.get_hash() == state_map.get_hash()
    changed = SharedStateMap.from_dict({**data, "description": "different"})
    assert changed != state_map


def test_hash_ignores_the_edsl_version():
    state_map = SharedStateMap.example()
    assert "edsl_version" not in state_map.to_dict(add_edsl_version=False)
    assert hash(state_map) == hash(SharedStateMap.example())


def test_code_rebuilds_an_equal_object():
    state_map = SharedStateMap.example()
    rebuilt = eval(state_map.code(), {"SharedStateMap": SharedStateMap})
    assert rebuilt == state_map
    assert "counter=Counter" in state_map._summary_repr()


def test_rejects_more_than_one_machine():
    machine = SharedStateMap.example().machine
    with pytest.raises(SharedStateAuthoringError, match="exactly one machine"):
        SharedStateMap(SharedState(a=machine, b=machine))


def test_rejects_other_serialization_versions():
    data = SharedStateMap.example().to_dict()
    for version in (1, 3):
        with pytest.raises(SharedStateAuthoringError, match="unsupported"):
            SharedStateMap.from_dict({**data, "version": version})


def test_rejects_a_non_string_description():
    with pytest.raises(SharedStateAuthoringError, match="description"):
        SharedStateMap(SharedStateMap.example().definition, description=3)


# ---- git package ------------------------------------------------------------


def test_git_package_layout_is_one_file_per_part(tmp_path):
    state_map = SharedStateMap.example()
    state_map.git.save(tmp_path / "counter.ep", message="initial")
    worktree = state_map.git.worktree_path

    names = sorted(p.name for p in worktree.iterdir() if not p.name.startswith("."))
    assert names == ["machine.json", "manifest.json", "state.json"]

    manifest = json.loads((worktree / "manifest.json").read_text())
    assert manifest["format"] == "edsl.shared_state.git_package"
    assert manifest["edsl_class_name"] == "SharedStateMap"
    assert manifest["state_id"] == "example-counter"
    assert manifest["machine_name"] == "counter"

    state = json.loads((worktree / "state.json").read_text())
    assert state == {
        "description": "A shared counter.",
        "machine_name": "counter",
        "state_id": "example-counter",
        "version": 2,
    }

    machine_text = (worktree / "machine.json").read_text()
    assert json.loads(machine_text) == state_map.machine.to_dict()
    # Pretty-printed in declaration order so field dependencies survive.
    assert machine_text == json.dumps(state_map.machine.to_dict(), indent=2) + "\n"


def test_git_round_trip(tmp_path):
    state_map = SharedStateMap.example()
    state_map.git.save(tmp_path / "counter.ep", message="initial")
    loaded = SharedStateMap.git.load(tmp_path / "counter.ep")
    assert loaded == state_map
    assert loaded.git.validate() == {"status": "ok", "errors": []}


def test_commits_and_tags_pin_definition_versions(tmp_path):
    path = tmp_path / "counter.ep"
    state_map = SharedStateMap.example()
    first = state_map.git.save(path, message="v1")
    state_map.git.tag("launch")
    state_map.definition = with_double_view(state_map)
    second = state_map.git.save(message="v2: add double view")

    at_first = SharedStateMap.git.load(path, ref=first["commit"])
    at_tag = SharedStateMap.git.load(path, ref="launch")
    latest = SharedStateMap.git.load(path)

    assert sorted(at_first.machine.view) == ["count"]
    assert at_tag == at_first
    assert sorted(latest.machine.view) == ["count", "double"]
    assert [entry["message"] for entry in latest.git.log()][:2] == ["v2: add double view", "v1"]

    diff = latest.git.diff(first["commit"], second["commit"])
    assert "machine.json" in diff
    assert '"double"' in diff
    assert "state.json" not in diff


def test_validate_reports_broken_packages(tmp_path):
    state_map = SharedStateMap.example()
    state_map.git.save(tmp_path / "counter.ep", message="initial")
    worktree = state_map.git.worktree_path

    (worktree / "state.json").write_text(
        json.dumps({"version": 2, "state_id": "other", "description": "", "machine_name": "counter"})
    )
    assert "manifest state_id does not match state.json" in _validate_package(worktree)

    (worktree / "machine.json").write_text(json.dumps({"name": "Broken"}))
    assert any(e.startswith("invalid shared state definition") for e in _validate_package(worktree))

    (worktree / "machine.json").unlink()
    assert "missing machine.json" in _validate_package(worktree)


def test_html_lists_fields_commands_and_views(tmp_path):
    state_map = SharedStateMap.example()
    state_map.git.save(tmp_path / "counter.ep", message="initial")
    page = state_map.git._bound_package().html()
    for text in ("example-counter", "Counter", "count", "increment"):
        assert text in page


# ---- attachment is unchanged ------------------------------------------------


def test_steps_from_a_loaded_package_match_the_original(tmp_path):
    original = SharedStateMap.example()
    original.git.save(tmp_path / "counter.ep", message="initial")
    loaded = SharedStateMap.git.load(tmp_path / "counter.ep")

    def survey_steps(state_map):
        counter = state_map.by("global").counter
        amount = QuestionNumerical(question_name="amount", question_text="How much?")
        survey = Survey([counter.read(step_id="r"), amount, counter.increment(by=amount.answer)])
        groups = survey.to_dict(add_edsl_version=False)["state_steps"]
        steps = [step for anchors in groups.values() for found in anchors.values() for step in found]
        for step in steps:
            step.pop("step_id")
        return steps

    steps = survey_steps(original)
    assert len(steps) == 2  # one read, one write
    assert survey_steps(loaded) == steps


def test_backend_runs_a_loaded_package(tmp_path):
    original = SharedStateMap.example()
    original.git.save(tmp_path / "counter.ep", message="initial")
    loaded = SharedStateMap.git.load(tmp_path / "counter.ep")

    backend = SQLiteStateBackend(loaded, tmp_path / "state.sqlite")
    counter = loaded.by("global").counter
    for i in (2, 3):
        backend.apply(resolve_write(counter.increment(by=i), StepContext({}, f"inc-{i}")))
    observed = backend.read(resolve_read(counter.read(), StepContext({}, "read")))
    assert observed.value["count"] == 5


# ---- CLI ----------------------------------------------------------------------


def _saved_package(tmp_path):
    path = tmp_path / "counter.ep"
    SharedStateMap.example().git.save(path, message="initial")
    return path


def test_ep_inspect_summarizes_a_shared_state_package(tmp_path):
    from click.testing import CliRunner

    import edsl.__main__ as cli_module

    result = CliRunner().invoke(cli_module.app, ["inspect", str(_saved_package(tmp_path))])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert data["object_type"] == "SharedStateMap"
    assert data["state_id"] == "example-counter"
    assert data["machine_name"] == "counter"
    assert data["commands"] == ["increment"]
    assert data["views"] == ["count"]


def test_ep_push_refuses_a_shared_state_package(tmp_path):
    from click.testing import CliRunner

    import edsl.__main__ as cli_module

    result = CliRunner().invoke(cli_module.app, ["push", str(_saved_package(tmp_path))])

    assert result.exit_code == cli_module.EXIT_USAGE
    error = json.loads(result.output)["error"]
    assert error["code"] == "UNSUPPORTED_OBJECT"
    assert "can't be pushed to Expected Parrot yet" in error["message"]


# ---- command inputs -----------------------------------------------------------


def test_a_command_input_may_be_called_name():
    from edsl.sharedstate import Command, Machine, StateType, arg, assign, field, state_field

    machine = Machine(
        name="Roster",
        constants={},
        fields={"names": state_field(StateType.sequence(StateType.text()), [])},
        commands={
            "join": Command(
                inputs={"name": StateType.text()},
                effects=(assign("names", field("names").appended(arg("name"))),),
            )
        },
        view={"names": field("names")},
    )
    roster = SharedStateMap(SharedState(roster=machine)).by("global").roster

    via_attribute = roster.join(name="Ada")
    via_command = roster.command("join", name="Bo")

    assert via_attribute.command == via_command.command == "join"
    assert via_attribute.inputs == {"name": "Ada"}
    assert via_command.inputs == {"name": "Bo"}


def test_field_order_survives_package_and_json_inspection(tmp_path):
    from click.testing import CliRunner
    from edsl.__main__ import app
    from edsl.sharedstate import StateType, state_field

    machine = SharedStateMap.example().machine
    machine.fields["alias"] = state_field(StateType.number(), field("count"))
    state = SharedStateMap(SharedState(counter=machine), state_id="ordered")
    package, exported = tmp_path / "ordered.ep", tmp_path / "ordered.json"
    state.git.save(package, sync_coop=False)
    loaded = SharedStateMap.git.load(package, sync_coop=False)
    assert list(loaded.machine.fields) == ["count", "alias"]
    runner = CliRunner()
    for args in ([str(package), "--save", str(exported)], [str(exported)]):
        result = runner.invoke(app, ["inspect", *args])
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"]["state_id"] == "ordered"
