"""Selective calls and local encounters in a declarative population."""

from dataclasses import replace
import os

import pytest

from edsl import Model, QuestionFreeText
from edsl.sharedstate import (
    Ask,
    Command,
    Each,
    Machine,
    Member,
    Own,
    Pair,
    Population,
    Simulation,
    StateType as T,
    Views,
    arg,
    assign,
    field,
    state_field,
)
from edsl.examples.shared_state.small_town import STEPS, VENUES, streets, town

rust = pytest.mark.skipif(os.getenv("EDSL_TEST_RUST") != "1", reason="requires Rust")


def neighbors():
    machine = Machine(
        "Neighbor",
        {},
        {k: state_field(T.text(), "") for k in ("place", "name", "heard", "answer")},
        {
            "start": Command(
                {"place": T.text(), "name": T.text()},
                (assign("place", arg("place")), assign("name", arg("name"))),
            ),
            "meet": Command({"who": T.text()}, (assign("heard", arg("who")),)),
            "listen": Command({"answer": T.text()}, (assign("answer", arg("answer")),)),
        },
        dict(
            name=field("name"),
            place=field("place"),
            heard=field("heard"),
            answer=field("answer"),
            left=field("name").contains("A"),
            right=~field("name").contains("A"),
            matched=field("heard") != "",
        ),
    )
    q = QuestionFreeText(
        question_name="comment",
        question_text="Who did you meet? {{ name }} saw {{ friend }}",
    )
    members = [
        dict(name=name, place=p)
        for name, p in [
            ("A1", "shop"),
            ("B1", "library"),
            ("A2", "library"),
            ("B2", "shop"),
            ("A3", "park"),
        ]
    ]
    return Simulation(
        {"people": Population(machine, members=members)},
        setup=[
            Each("people", "start", dict(name=Member("name"), place=Member("place")))
        ],
        schedule=[
            Pair("people", "meet", "left", "right", {"who": "name"}, by="place"),
            Ask(
                q.by(Model("test", canned_response="hello")),
                scenario=dict(name=Own("name"), friend=Own("heard")),
                then=Each("people", "listen", dict(answer=q.answer), where="matched"),
            ),
        ],
        record={k: Views("people", k) for k in ("heard", "answer")},
        max_rounds=1,
        trace=True,
    )


def test_encounters_and_member_scenarios():
    plan = neighbors()
    restored = Simulation.from_json(plan.to_json())
    assert restored.to_dict() == plan.to_dict()
    result = restored.run()
    row = result.rows["runs"][0]
    assert row["heard"] == ["B2", "A2", "B1", "A1", ""]
    assert row["answer"] == ["hello"] * 4 + [""]
    assert [r["scenario"]["friend"] for r in result.rows["decisions"]] == row["heard"][
        :4
    ]
    assert len(result.rows["decisions"]) == 4
    assert plan.run(replay=result).rows == result.rows


def test_invalid_member_sources():
    plan = neighbors()
    with pytest.raises(ValueError, match="Pair.by"):
        replace(plan, schedule=[replace(plan.schedule[0], by="unknown")]).validate()
    with pytest.raises(ValueError, match="Each.where"):
        replace(
            plan, schedule=[Each("people", "listen", {"answer": "x"}, where="missing")]
        ).validate()
    with pytest.raises(ValueError, match="Boolean"):
        replace(
            plan, schedule=[Each("people", "listen", {"answer": "x"}, where="name")]
        ).run()
    with pytest.raises(ValueError, match="Own"):
        replace(plan, record={"name": Own("name")}).validate()


@rust
def test_grouped_pair_and_filter_parity():
    plan = neighbors()
    result = plan.run(backend="rust", optimize=True)
    assert result.rows == plan.run(replay=result).rows
    # Even with no Ask, optimization must preserve skipped members.
    simple = replace(
        plan,
        schedule=[
            plan.schedule[0],
            Each("people", "listen", {"answer": Own("heard")}, where="matched"),
        ],
    )
    assert simple.run(backend="rust", optimize=True).rows == simple.run().rows


def test_connected_streets_and_places():
    points, hops = streets()
    for origin in points:
        for goal in VENUES:
            here = origin
            for _ in range(8):
                x, y = points[here]
                here = hops[here][goal]
                a, b = points[here]
                assert a == x or y == b
            assert here == goal


def test_small_town_script():
    plan = town(
        people=[
            ("Ada", "Cafe", "host"),
            ("Ben", "Bakery", "visitor"),
            ("Mara", "Pier", "candidate"),
        ]
    )
    assert plan.max_rounds == 2 * STEPS
    result = replace(plan, max_rounds=12).run()
    assert result.rows["rounds"][0]["invited_by"] == ["self", "", ""]
    assert result.rows["rounds"][0]["news_from"] == ["", "", "self"]
    assert (
        len([d for d in result.rows["decisions"] if d["question"] == "itinerary"]) == 3
    )
    assert result.rows["rounds"][1]["place"][0] != "Bakery"
    assert result.rows["rounds"][10]["place"] == ["Bakery"] * 3
    assert result.rows["runs"][0]["rejections"] == 0
