"""A quota check observes a threshold. It never holds a seat."""

import pytest

from edsl.sharedstate import Machine, completion_quota
from edsl.sharedstate.dsl_runtime import Runtime


@pytest.mark.parametrize("limit", [True, -1, 1.5, "2"])
def test_limit_must_be_nonnegative_integer(limit):
    with pytest.raises(ValueError, match="nonnegative"):
        completion_quota(limit)


def test_completion_is_private_idempotent_and_permits_in_flight_finishes():
    runtime = Runtime()
    machine = Machine.from_json(completion_quota(1).to_json())
    state = runtime.initial_state(machine)

    def record(person):
        return runtime.execute(machine, state, "record", {"respondent_id": person})

    def view(person):
        return runtime.render_view(machine, state, current={"respondent_id": person})

    assert record(" ").event["reason_code"] == "missing_respondent_id"
    assert not view("first")["met"] and not view("second")["met"]
    state = record("first").state
    assert view("first") == {"met": True, "counted": True}
    assert view("second") == {"met": True, "counted": False}
    assert record("first").event["status"] == "noop"
    state = record("second").state
    assert len(state["completed"]) == 2
    assert runtime.initial_state(machine)["completed"] == {}
