import json

from edsl.sharedstate import (
    Command,
    Machine,
    StateType,
    arg,
    assign,
    field,
    state_field,
)
from edsl.sharedstate.playground import playground_request


def test_browser_booking_branch_and_participant_view():
    def run(action, **data):
        return playground_request(
            {"action": action, "example": "appointment_booking", **data}
        )

    start = run("start")
    first, second = start["machine"]["cases"][:2]

    def step(snapshot, call):
        return run("step", state=snapshot["state"], closed=snapshot["closed"], **call)

    held = step(start, first)
    rejected = step(held, second)
    assert rejected["event"]["status"] == "rejected"
    assert rejected["changes"] == []
    assert rejected["state"] == held["state"]
    assert step(start, second)["event"]["status"] == "applied"

    view = run(
        "read",
        state=held["state"],
        closed=False,
        current=json.dumps({"respondent_id": "A", "reservation_id": "a1"}),
    )
    assert json.loads(view["view"])["status"] == "held"
    assert run("step", state=start["state"], closed=False, close=True)["closed"]


def test_browser_json_round_trip_preserves_exact_integers():
    machine = Machine(
        name="LargeInteger",
        constants={},
        fields={"n": state_field(StateType.integer(), 0)},
        commands={
            "set": Command(
                inputs={"n": StateType.integer()}, effects=(assign("n", arg("n")),)
            )
        },
        view={"n": field("n")},
    )
    payload = {"definition": machine.to_json()}
    initial = playground_request(dict(payload, action="start"))
    assert initial["machine"]["source_type"] == "Machine JSON"
    number = 2**80 + 1
    after = playground_request(
        dict(
            payload,
            action="step",
            state=initial["state"],
            closed=False,
            command="set",
            inputs={"n": str(number)},
        )
    )
    assert json.loads(after["state"]) == json.loads(after["view"]) == {"n": number}
    assert json.loads(after["receipt"])["inputs"]["n"] == number
    assert after["changes"] == [{"field": "n", "before": "0", "after": str(number)}]
