from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pytest

from edsl.sharedstate import (
    Machine,
    Runtime,
    SharedState,
    SharedStateMap,
    SQLiteStateBackend,
    balanced_allocator,
    resolve_write,
)
from edsl.sharedstate.steps import StepContext


def test_every_prefix_balances_and_retries_do_not_recount():
    machine = Machine.from_json(
        balanced_allocator(["A", "B", "C"], seed="test").to_json()
    )
    runtime = Runtime()
    state = runtime.initial_state(machine)
    seen = []
    for i in range(31):
        rid = f"person-{i}"
        previous = state
        state = runtime.execute(
            machine, state, "allocate", {"respondent_id": rid}
        ).state
        arm = state["assignments"][rid]
        assert previous["counts"][arm] == min(previous["counts"].values())
        assert max(state["counts"].values()) - min(state["counts"].values()) <= 1
        assert dict(Counter(state["assignments"].values())) == {
            k: v for k, v in state["counts"].items() if v
        }
        repeated = runtime.execute(
            machine, state, "allocate", {"respondent_id": "person-0"}
        )
        assert repeated.state == state and repeated.event["status"] == "noop"
        seen.append(arm)
    replay = runtime.initial_state(machine)
    for i in range(31):
        replay = runtime.execute(
            machine, replay, "allocate", {"respondent_id": f"person-{i}"}
        ).state
    assert replay == state
    assert runtime.render_view(
        machine, state, current={"respondent_id": "person-0"}
    ) == {"alternative": seen[0]}
    assert runtime.render_view(machine, state, current={"respondent_id": "new"}) == {
        "alternative": None
    }
    rejected = runtime.execute(machine, state, "allocate", {"respondent_id": " "})
    assert (
        rejected.state == state
        and rejected.event["reason_code"] == "missing_respondent_id"
    )


def test_concurrent_writers_restart_and_isolated_scopes(tmp_path):
    spaces = SharedStateMap(
        SharedState(allocator=balanced_allocator(["A", "B", "C"], seed="races"))
    )
    path = tmp_path / "allocation.sqlite"
    backend = SQLiteStateBackend(spaces, path)
    target = spaces.by("study").allocator
    operations = [
        resolve_write(
            target.allocate(respondent_id=f"R{i}"), StepContext({}, f"delivery-{i}")
        )
        for i in range(30)
    ]
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(backend.apply, operations + operations[:5]))
    state = backend.snapshot("study").state["allocator"]
    assert state["counts"] == {"A": 10, "B": 10, "C": 10}
    assert len(state["assignments"]) == 30
    restarted = SQLiteStateBackend(SharedStateMap.from_dict(spaces.to_dict()), path)
    # New delivery/step IDs must also be idempotent at the respondent level.
    restarted.apply(
        resolve_write(
            target.allocate(respondent_id="R0"), StepContext({}, "new-delivery")
        )
    )
    assert restarted.snapshot("study").state["allocator"] == state
    other = spaces.by("other-study").allocator
    restarted.apply(
        resolve_write(other.allocate(respondent_id="R0"), StepContext({}, "other"))
    )
    assert (
        sum(restarted.snapshot("other-study").state["allocator"]["counts"].values())
        == 1
    )
    assert restarted.snapshot("study").state["allocator"] == state


@pytest.mark.parametrize(
    "alternatives", [[], ["A"], ["A", "A"], ["A", ""], ["A", 1], "AB"]
)
def test_invalid_alternatives(alternatives):
    with pytest.raises(ValueError):
        balanced_allocator(alternatives)


def test_balanced_subset_restarts_and_counts_each_item_once_per_respondent(tmp_path):
    arms = ["A", "B", "C", "D"]
    machine = balanced_allocator(arms, seed="subset-test", sample_size=2)
    spaces = SharedStateMap(SharedState(subset=machine))
    backend = SQLiteStateBackend(spaces, tmp_path / "subset.sqlite")
    handle = spaces.by("study").subset

    def allocation(i, delivery):
        return resolve_write(
            handle.allocate(respondent_id=str(i)), StepContext({}, delivery)
        )

    writes = [allocation(i, f"first-{i}") for i in range(60)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(backend.apply, writes))
    state = backend.snapshot("study").state["subset"]
    assert set(state["counts"].values()) == {30}
    assert len(state["assignments"]) == 60
    assert len({frozenset(v) for v in state["assignments"].values()}) == 6
    assert all(len(set(v)) == len(v) == 2 for v in state["assignments"].values())
    restored = SQLiteStateBackend(
        SharedStateMap.from_dict(spaces.to_dict()), tmp_path / "subset.sqlite"
    )
    for i in range(60):
        restored.apply(allocation(i, f"resume-{i}"))
    assert restored.snapshot("study").state["subset"] == state


@pytest.mark.parametrize("size", [0, 5, True, 2.5])
def test_balanced_subset_rejects_invalid_size(size):
    with pytest.raises(ValueError, match="sample_size"):
        balanced_allocator(["A", "B", "C", "D"], sample_size=size)


def test_subset_preserves_seeded_ties_and_presentation_order():
    runtime = Runtime()
    machine = balanced_allocator(list("01234"), seed="fixed", sample_size=2)
    state = runtime.initial_state(machine)
    for i, expected in enumerate(
        [["0", "2"], ["1", "3"], ["4", "1"], ["4", "3"], ["2", "0"]]
    ):
        rid = str(i)
        state = runtime.execute(
            machine, state, "allocate", {"respondent_id": rid}
        ).state
        assert state["assignments"][rid] == expected


def test_large_block_sample_reserves_and_validates_with_standard_limits():
    from edsl.sharedstate.dsl_runtime import DSLValidationError

    runtime = Runtime()
    machine = balanced_allocator(
        [str(i) for i in range(359)], seed="large", sample_size=150
    )
    state = runtime.initial_state(machine)
    for i in range(6):
        request = {"respondent_id": str(i)}
        state = runtime.execute(machine, state, "allocate", request).state
        chosen = runtime.render_view(machine, state, current=request)["alternative"]
        assert len(chosen) == len(set(chosen)) == 150
        assert runtime.execute(machine, state, "allocate", request).state == state
    assert max(state["counts"].values()) - min(state["counts"].values()) == 1
    assert sum(state["counts"].values()) == 900
    state["assignments"]["0"][0] = "unrecognized"
    with pytest.raises(DSLValidationError, match="must be one of"):
        runtime.execute(machine, state, "allocate", {"respondent_id": "0"})
