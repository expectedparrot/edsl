"""Exercise the same rounds and state bindings as the local model example."""

import pytest

from edsl import Results
from edsl.examples.shared_state.machine_primitives.message_board import build_machine
from edsl.examples.shared_state.vacation_board import (
    DAYS,
    board_state,
    build_job,
    run,
    save_board,
)
from edsl.sharedstate import Machine
from edsl.sharedstate.dsl_runtime import Runtime


def test_claim_and_reply_are_atomic():
    machine = Machine.from_json(build_machine(["Arrival"]).to_json())
    runtime = Runtime()

    def post(state, target, body="Hello"):
        return runtime.execute(
            machine,
            state,
            "post",
            {"target": target, "body": body, "round": 1, "author": "A"},
        )

    state = post(runtime.initial_state(machine), "Arrival").state
    for target, body in [
        ("Arrival", "Duplicate"),
        ("Post 2", "Future"),
        ("Post 1", "  "),
    ]:
        rejected = post(state, target, body)
        assert rejected.event["status"] == "rejected"
        assert rejected.state == state
    state = post(state, "Post 1").state
    state = post(state, "Post 2").state
    state = post(state, "New thread").state
    assert [m["topic"] for m in state["messages"]] == ["Arrival"] * 3 + ["General"]
    assert [m["reply_to"] for m in state["messages"]] == [
        None,
        "Post 1",
        "Post 2",
        None,
    ]


@pytest.mark.parametrize("n,rounds", [(1, None), (4, 4), (9, None), (3, 1)])
def test_live_board(n, rounds):
    job = build_job(n, rounds)
    results = run(job)
    state = board_state(results)
    events = results.shared_state["bindings"][0]["events"]
    messages = state["messages"]
    assert (
        len(messages)
        == len(results)
        == n * job.run_config.parameters.interview_schedule.count
    )
    assert len(events) == 2 * len(messages)
    assert list(state["owners"].keys()) == list(DAYS)[: len(messages)]
    for index, m in enumerate(messages):
        read, write = events[2 * index : 2 * index + 2]
        assert read["value"]["messages"] == messages[:index]
        assert write["status"] == "applied"
        assert m["author"] == job.agents[index % n].name
        assert m["round"] == 1 + index // n
        if index >= len(DAYS):
            assert m["reply_to"] in read["value"]["options"]
            if n > 1:
                assert all(
                    p["id"] not in read["value"]["options"]
                    for p in messages[:index]
                    if p["author"] == m["author"]
                )


def test_replay_saved_results(tmp_path):
    path = tmp_path / "results.ep"
    results = run(build_job())
    results.save(str(path))
    restored = Results.load(str(path))
    assert board_state(restored) == board_state(results)
    board_state(restored)["messages"][0]["body"] = "</script><script>alert(1)</script>"
    output = tmp_path / "board.html"
    save_board(restored, output)
    html = output.read_text()
    assert "r/GermanyTrip" in html
    assert "</script><script>" not in html
