"""Exercise two decision stages per round with four returning participants."""

from copy import deepcopy

import pytest

from edsl.sharedstate.explorer import Explorer
from edsl.workflows.templates import load_template


@pytest.fixture(scope="module")
def goods():
    return Explorer.example("public_goods_punishment")


@pytest.mark.parametrize(
    "script", ["targeted", "no-punishment", "fractional", "mutual-losses"]
)
def test_rehearsal(goods, script):
    events = goods.simulate([dict(p, script=script) for p in goods.people], auto=True)
    _, case = load_template(goods.template).rehearsal(script)
    expected = case["expected_state"][0]["machines"]["ledger"]
    assert len(events) == 40
    assert [len(e["feedback"]) for e in events if "feedback" in e] == [4, 4]
    for key, value in expected.items():
        assert events[-1]["state"][key] == value
    assert events[-1]["complete"]
    for e in events:
        assert not e["state"]["punishments"]
        assert len(e["state"]["contributions"]) in (0, 4)
        if e["kind"] == "question":
            if e["label"] == "points":
                assert (
                    goods.people[e["person"]]["traits"]["respondent_id"]
                    not in e["options"]
                )
                assert len(e["view"]["contributions"]) == 4
            else:
                assert e["view"] is None


def test_rerun_without_points(goods):
    people = deepcopy(goods.people)
    for person, row in zip(people, goods.decisions):
        if "contribution" in row["answers"]:
            person["answers"] = row["answers"]
        else:
            person["answers"] = {"points": dict.fromkeys(row["answers"]["points"], 0)}
    result = goods.simulate(people)
    assert sum(result[-1]["state"]["cumulative"].values()) == 140
    people[4]["answers"]["points"]["Player 2"] = 6
    with pytest.raises(ValueError):
        goods.simulate(people)
