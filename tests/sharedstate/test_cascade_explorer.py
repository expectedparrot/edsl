"""Integration checks against the bundled workflow and its saved rehearsal."""

from copy import deepcopy

import pytest

from edsl.sharedstate.explorer import Explorer
from edsl.workflows.templates import load_template


def test_cascade_rehearsal_and_feedback():
    source = Explorer.example("information_cascade")
    events = source.simulate(auto=True)
    _, case = load_template(source.template).rehearsal(source.case)
    expected = case["expected_state"][0]["machines"]["ledger"]
    assert [e["kind"] for e in events] == ["read", "question", "write"] * 6
    for i in range(6):
        read, question, write = events[i * 3 : i * 3 + 3]
        assert read["version"] == i
        assert read["view"]["truth"] is None
        assert read["view"]["private_signal"] == expected["signals"][str(i + 1)]
        assert len(read["view"]["prior_predictions"]) == i
        assert write["inputs"]["prediction"] == question["answer"]
        assert write["version"] == i + 1
    assert all(set(e["state"]) == {"decisions"} for e in events[:-1])
    assert events[-1]["complete"]
    assert events[-1]["state"] == expected
    assert len(events[-1]["feedback"]) == 6
    assert all("0 tokens" in text for text in events[-1]["feedback"])


def test_cascade_manual_history_and_isolated_paths():
    source = Explorer.example("information_cascade")
    people = deepcopy(source.people)
    people[0]["answers"] = {"prediction": "Blue"}
    second = source.simulate(people)[-1]
    assert "Position 1 chose Blue" in second["text"]
    assert second["view"]["prior_predictions"] == [
        {"position": "1", "prediction": "Blue"}
    ]
    assert "answer" not in second
    assert source.simulate()[-1]["view"]["prior_predictions"] == []
    own = source.simulate(
        [dict(p, follow_signal=True) for p in source.people], auto=True
    )[-1]
    assert own["state"]["decisions"] == own["state"]["signals"]
    assert sum(own["state"]["payoffs"].values()) == 200
    assert "100 tokens" in own["feedback"][3]
    people[0]["answers"] = {"prediction": "Green"}
    with pytest.raises(ValueError):
        source.simulate(people)
    with pytest.raises(ValueError, match="participant order"):
        source.simulate(people[::-1])
