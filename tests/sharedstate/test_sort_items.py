"""sort_items: stable, typed sorting of sequences inside Machine definitions."""

import json
import math

import pytest

from edsl.sharedstate import (
    Command,
    Machine,
    MachineValidationError,
    SQLiteStateBackend,
    SharedState,
    SharedStateMap,
    StateType,
    arg,
    assign,
    expr,
    field,
    local,
    record,
    resolve_read,
    resolve_write,
    sort_items,
    state_field,
    take,
)
from edsl.sharedstate.dsl_runtime import DSLValidationError, Runtime
from edsl.sharedstate.steps import StepContext

ENTRY = StateType.record({"name": StateType.text(), "score": StateType.number(minimum=0)})
PLAYS = [("Bo", 300), ("Ada", 1200), ("Cy", 300), ("Di", 50), ("Ed", 1200)]


def board(view):
    return Machine(
        name="Board",
        constants={},
        fields={"scores": state_field(StateType.sequence(ENTRY), [])},
        commands={
            "submit": Command(
                inputs={"player": StateType.text(), "score": StateType.number(minimum=0)},
                effects=(
                    assign(
                        "scores",
                        field("scores").appended(record(name=arg("player"), score=arg("score"))),
                    ),
                ),
            )
        },
        view=view,
    )


def render(view, plays=PLAYS):
    machine = board(view)
    machine.validate()
    runtime = Runtime()
    state = runtime.initial_state(machine)
    for name, score in plays:
        state = runtime.execute(machine, state, "submit", {"player": name, "score": score}).state
    return runtime.render_view(machine, state)


def names(entries):
    return [entry["name"] for entry in entries]


def evaluate(expression):
    machine = Machine(
        name="Eval",
        constants={},
        fields={"out": state_field(StateType.any(), None)},
        commands={"run": Command({}, (assign("out", expression),))},
        view={"out": field("out")},
    )
    runtime = Runtime()
    return runtime.execute(machine, runtime.initial_state(machine), "run", {}).state["out"]


by_score = local("e").get("score")


# ---- ordering -------------------------------------------------------------------


def test_ascending_and_descending_are_stable_on_ties():
    view = render(
        {
            "up": sort_items(field("scores"), item="e", key=by_score),
            "down": sort_items(field("scores"), item="e", key=by_score, descending=True),
        }
    )
    # Equal keys keep input order in both directions (Bo before Cy, Ada before Ed).
    assert names(view["up"]) == ["Di", "Bo", "Cy", "Ada", "Ed"]
    assert names(view["down"]) == ["Ada", "Ed", "Bo", "Cy", "Di"]


def test_leaderboard_top_n_with_method_chaining():
    view = render(
        {"top3": field("scores").sorted_by(item="e", key=by_score, descending=True).taken(3)}
    )
    assert view["top3"] == [
        {"name": "Ada", "score": 1200},
        {"name": "Ed", "score": 1200},
        {"name": "Bo", "score": 300},
    ]


def test_text_keys_and_list_keys():
    view = render(
        {
            "alpha": sort_items(field("scores"), item="e", key=local("e").get("name")),
            "score_then_name": sort_items(
                field("scores"), item="e", key=[by_score, local("e").get("name")], descending=True
            ),
        }
    )
    assert names(view["alpha"]) == ["Ada", "Bo", "Cy", "Di", "Ed"]
    assert names(view["score_then_name"]) == ["Ed", "Ada", "Cy", "Bo", "Di"]


def test_mixed_integers_and_floats_compare_as_numbers():
    assert evaluate(sort_items([2, 1.5, 3, 0.5], item="x", key=local("x"))) == [0.5, 1.5, 2, 3]


def test_empty_sequence_sorts_to_empty():
    assert render({"up": sort_items(field("scores"), item="e", key=by_score)}, plays=[]) == {"up": []}


def test_items_are_not_changed():
    view = render({"up": sort_items(field("scores"), item="e", key=by_score)})
    assert sorted(map(json.dumps, view["up"])) == sorted(
        json.dumps({"name": n, "score": s}) for n, s in PLAYS
    )


# ---- runtime errors ---------------------------------------------------------


@pytest.mark.parametrize(
    "items, match",
    [
        ([1, "a"], "same shape"),
        ([[1, "a"], ["b", 2]], "same shape"),
        ([[1], [1, 2]], "same shape"),
        ([True, False], "numbers or text"),
        ([None, 1], "numbers or text"),
        ([{"a": 1}], "numbers or text"),
        ([[]], "nonempty"),
        ([math.inf, 1], "finite"),
    ],
)
def test_bad_keys_fail_explicitly(items, match):
    with pytest.raises(DSLValidationError, match=match):
        evaluate(sort_items(items, item="x", key=local("x")))


# ---- static validation --------------------------------------------------------


def test_static_checks_reject_bad_definitions():
    good = sort_items(field("scores"), item="e", key=by_score)
    board({"ok": good}).validate()

    with pytest.raises(MachineValidationError, match="unknown sort_items options"):
        board({"v": expr("sort_items", field("scores"), item="e", key=by_score, reverse=True)}).validate()
    with pytest.raises(MachineValidationError, match="descending must be true or false"):
        board({"v": sort_items(field("scores"), item="e", key=by_score, descending="yes")}).validate()
    with pytest.raises(MachineValidationError, match="identifier item name"):
        board({"v": sort_items(field("scores"), item="not valid", key=by_score)}).validate()
    with pytest.raises(MachineValidationError, match="requires options"):
        board({"v": expr("sort_items", field("scores"), item="e")}).validate()
    with pytest.raises(MachineValidationError, match="sort_items requires"):
        board({"v": sort_items(field("scores").length(), item="e", key=by_score)}).validate()
    with pytest.raises(MachineValidationError, match="sort_items key requires"):
        board({"v": sort_items(field("scores"), item="e", key=local("e"))}).validate()


def test_declares_its_capability():
    machine = board({"v": sort_items(field("scores"), item="e", key=by_score)})
    assert "expression:sort_items@1" in machine.required_capabilities()["requires"]


# ---- transport and backends ---------------------------------------------------


def test_round_trips_through_json():
    machine = board({"top": take(sort_items(field("scores"), item="e", key=by_score, descending=True), 2)})
    restored = Machine.from_dict(json.loads(json.dumps(machine.to_dict())))
    assert restored.to_dict() == machine.to_dict()
    restored.validate()


def test_sqlite_backend_serves_a_sorted_view(tmp_path):
    view = {"top3": field("scores").sorted_by(item="e", key=by_score, descending=True).taken(3)}
    state_map = SharedStateMap(SharedState(board=board(view)), state_id="leaderboard")
    backend = SQLiteStateBackend(state_map, tmp_path / "state.sqlite")
    handle = state_map.by("global").board
    for i, (name, score) in enumerate(PLAYS):
        backend.apply(resolve_write(handle.submit(player=name, score=score), StepContext({}, f"s{i}")))
    observed = backend.read(resolve_read(handle.read(), StepContext({}, "read")))
    assert names(observed.value["top3"]) == ["Ada", "Ed", "Bo"]


def test_sort_large_integers_without_float_conversion():
    assert evaluate(sort_items([10**400, 1], item="x", key=local("x"))) == [1, 10**400]


def test_sort_bounds_combined_keys_and_comparisons():
    from edsl.sharedstate.resources import ExecutionLimits, ResourceLimitError

    values = list(range(64))
    expression = sort_items(values, item="x", key=expr("multiply", "a", 500))
    with pytest.raises(ResourceLimitError, match="max_value_bytes"):
        Runtime(limits=ExecutionLimits(max_value_bytes=8000)).evaluate(expression, {})
    expression = sort_items(values, item="x", key=local("x"))
    with pytest.raises(ResourceLimitError, match="max_steps"):
        Runtime(limits=ExecutionLimits(max_steps=1000)).evaluate(expression, {})


def test_rust_computed_keys_stability_and_invalid_shapes():
    import os

    if os.getenv("EDSL_TEST_RUST") != "1":
        pytest.skip("requires Rust")
    entries = field("scores")
    machine = board({
        "descending": entries.sorted_by(item="e", key=by_score * 2, descending=True),
        "mixed": entries.sorted_by(item="e", key=[by_score, local("e").get("name")]),
    })
    with machine.session(backend="rust") as session:
        assert session.render_view() == {"descending": [], "mixed": []}
        for name, score in PLAYS:
            session.execute("submit", {"player": name, "score": score})
        assert session.render_view() == render(machine.view)

    machine = Machine(
        "Sort", {}, {"out": state_field(StateType.any(), None)},
        {"sort": Command({"items": StateType.sequence(StateType.any())},
                         (assign("out", sort_items(arg("items"), item="x", key=local("x"))),))},
        {"out": field("out")},
    )
    with machine.session(backend="rust") as session:
        for items in ([1, "a"], [True], [[]], [[1], [2, 3]], [[1], 1], [None]):
            with pytest.raises(DSLValidationError, match="sort_items"):
                session.execute("sort", {"items": items})
        session.execute("sort", {"items": [2.5, 1, 3]})
        assert session.snapshot()["out"] == [1, 2.5, 3]
