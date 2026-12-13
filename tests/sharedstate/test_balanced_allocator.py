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
