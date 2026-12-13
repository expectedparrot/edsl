"""Check the fishing pond against the common-pool workflow's own rehearsals."""

from copy import deepcopy

import pytest

from edsl.sharedstate.explorer import Explorer
from edsl.workflows.templates import load_template


@pytest.fixture(scope="module")
def pond():
    return Explorer.example("common_pool_resource")


@pytest.mark.parametrize(
    "script,stock",
    [
        ("sustainable", [40, 40]),
        ("depletion", [0, 0]),
        ("regrowth", [30, 15]),
        ("no-extraction", [40, 40]),
        ("unequal-rationing", [0, 0]),
    ],
)
def test_script(pond, script, stock):
    events = pond.simulate([dict(p, script=script) for p in pond.people], auto=True)
    settled = [e for e in events if e.get("feedback")]
    assert [e["state"]["stock"] for e in settled] == stock
    assert [e["complete"] for e in settled] == [False, True]
    assert all(len(e["feedback"]) == 4 for e in settled)
    _, case = load_template(pond.template).rehearsal(script)
    expected = case["expected_state"][0]["machines"]["ledger"]
    for k, v in expected.items():
        if k != "requests":
            assert settled[-1]["state"][k] == v
    assert settled[-1]["state"]["sealed"] == 0


def test_same_players_and_sealed_round(pond):
    assert [p["round"] for p in pond.people] == [1] * 4 + [2] * 4
    assert [p["traits"] for p in pond.people[:4]] == [
        p["traits"] for p in pond.people[4:]
    ]
    people = deepcopy(pond.people)
    for p, request in zip(people, [20, 10, 10, 10]):
        p["answers"] = {"request": request}
    events = pond.simulate(people)
    questions = [e for e in events if e["kind"] == "question"]
    assert [q["version"] for q in questions] == [0, 0, 0, 0, 4]
    assert [q["view"]["stock"] for q in questions] == [40, 40, 40, 40, 0]
    assert all(q["view"] == questions[0]["view"] for q in questions[:4])
    assert all("requests" not in e["state"] for e in events)
    assert list(questions[-1]["view"]["last_allocations"].values()) == [16, 8, 8, 8]
    assert pond.simulate()[-1]["state"]["stock"] == 40
    people[0]["answers"] = {"request": 21}
    with pytest.raises(ValueError):
        pond.simulate(people)
