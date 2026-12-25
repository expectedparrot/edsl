"""Review, execute, intervene on and replay a generated experiment offline."""

import json
import os

import pytest

from edsl import Model
from edsl.sharedstate import CausalStudy, FittedSCM, Simulation


@pytest.fixture
def draft():
    return dict(
        treatments={
            "stock": dict(description="Items in stock", levels=[1, 2, 3]),
            "distance": dict(description="Travel distance", levels=[1, 2, 3]),
        },
        decisions=[
            dict(
                actor="buyer",
                name="order",
                description="Units ordered",
                question="Choose a quantity.",
                observes=["distance"],
                options={"Single": 1, "Double": 2},
                parents={"distance": "positive"},
            ),
            dict(
                actor="store",
                name="filled",
                description="Order filled",
                question="Can you supply the items?",
                observes=["order", "stock"],
                options={"No": 0, "Yes": 1},
                parents={"order": "negative", "stock": "positive"},
            ),
        ],
    )


def test_proposal_and_external_assignment(draft):
    claim = "More travel increases order size. Larger orders are harder to fill."
    model = Model("test", canned_response=json.dumps(draft))
    study = CausalStudy.propose(claim, model=model)
    assert CausalStudy.from_json(study.to_json()) == study
    assert study.proposal["job"]["model"]["model"] == "test"
    assert (study.run_count, study.decision_count) == (9, 18)
    study.check_visibility(order=["distance"], filled=["stock", "order"])
    with pytest.raises(ValueError, match="Actual inputs"):
        study.check_visibility(
            order=["distance"], filled=["distance", "stock", "order"]
        )
    assigned = study.intervene("order")
    assert set(assigned.treatments) == {"stock", "order"}
    assert assigned.decision_count == 6
    assert assigned.scm.paths == {"filled": draft["decisions"][1]["parents"]}
    assert study.intervene("order", levels=[2, 3, 4]).run_count == 9
    assert "distance" in study.treatments
    with pytest.raises(ValueError, match="No later"):
        study.intervene("filled")
    with pytest.raises(ValueError, match="Unknown decision"):
        study.intervene("absent")
    with pytest.raises(ValueError, match="model per role"):
        assigned.design({"buyer": model})


def test_incomplete_or_ambiguous_model_response():
    with pytest.raises(ValueError, match="Duplicate field"):
        CausalStudy.propose(
            "Claim",
            model=Model("test", canned_response='{"treatments":{}, "treatments":{}}'),
        )


@pytest.mark.parametrize(
    "change",
    [
        {"question": "Undeclared {{ stock }}"},
        {"options": {"one": 1, "two": 1}},
        {"actor": "_private"},
        {"parents": {"stock": "positive"}},
        {"observes": ["filled"]},
        {"name": "distance"},
        {"extra": "ignored"},
        {"parents": {"distance": "unclear"}},
    ],
)
def test_reject_bad_draft(draft, change):
    draft["decisions"][0].update(change)
    with pytest.raises(ValueError):
        CausalStudy("test", **draft)


def test_separate_information_and_causal_graph(draft):
    draft["decisions"][1]["observes"].append("distance")
    study = CausalStudy("test", **draft)
    assigned = study.intervene("order")
    assert "distance" in assigned.treatments
    assert "distance" not in assigned.scm.paths["filled"]
    assert study.scm.paths["order"] == {"distance": "positive"}


@pytest.mark.parametrize(
    "backend",
    [
        "python",
        pytest.param(
            "rust",
            marks=pytest.mark.skipif(
                os.getenv("EDSL_TEST_RUST") != "1", reason="requires Rust"
            ),
        ),
    ],
)
def test_private_decisions_and_partial_fit(draft, backend):
    study = CausalStudy("Test", **draft)
    plan = study.design(
        {
            "buyer": Model("test", canned_response="2"),
            "store": Model("test", canned_response="1"),
        }
    )
    result = plan.run(backend=backend)
    assert Simulation.from_json(plan.to_json()).run(replay=result).rows == result.rows
    support = result.decision_support(result).to_dicts()
    assert len(support) == 6
    assert all(r["count"] == 6 and r["distinct_answers"] == 1 for r in support)
    for d in result.rows["decisions"]:
        if d["machine"] == "store":
            assert set(d["scenario"]) == {"order", "stock"}
            assert d["scenario"]["order"] == 2
        else:
            assert set(d["scenario"]) == {"distance"}
    assert all(r["order"] == 2 and r["filled"] == 1 for r in result.rows["runs"])
    with pytest.raises(ValueError, match="No variation in order"):
        study.scm.fit(result)
    fit = study.scm.fit(result, allow_partial=True)
    assert set(fit.issues) == {"filled"}
    assert fit.effects.to_dicts()[1]["estimate"] is None
    assert FittedSCM.from_json(fit.to_json()) == fit
    with pytest.raises(ValueError, match="Rank deficient"):
        fit.predict(distance=1, stock=2)
    assert fit.predict(distance=1, stock=2, filled=0)["order"] == pytest.approx(2)
    with pytest.raises(ValueError, match="Missing"):
        study.scm.fit([{}], allow_partial=True)
    # Even after local edits, review runs again before producing a plan.
    study.decisions[0]["description"] = "{{ secret }}"
    with pytest.raises(ValueError, match="template"):
        study.design(Model("test"))


def test_intervening_retains_other_upstream_choices(draft):
    d = draft["decisions"]
    d.insert(
        1,
        dict(
            actor="buyer",
            name="priority",
            question="Rush delivery?",
            description="Express shipping",
            observes=["distance"],
            options={"Standard": 0, "Rush": 1},
            parents={"distance": "positive"},
        ),
    )
    d[-1]["observes"].append("priority")
    study = CausalStudy("Claim", **draft)
    assert len(study.design(Model("test")).machines["buyer"].commands) == 2
    assigned = study.intervene("order")
    assert [r["name"] for r in assigned.decisions] == ["priority", "filled"]
    assert assigned.run_count == 18
