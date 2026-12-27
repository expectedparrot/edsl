"""Auction outcomes are computed by the exchange, independently of SCM signs."""

from dataclasses import replace
import os

import pytest

from edsl.examples.shared_state.supply_auction import market
from edsl.sharedstate import CausalStudy, Hypothesis, Simulation, Views


def study():
    return CausalStudy(
        "More sellers increase volume and lower price.",
        treatments={"sellers": dict(description="Sellers", levels=[25, 50, 100, 200])},
        outcomes=[
            dict(
                name="quantity", description="Trades", parents={"sellers": "positive"}
            ),
            dict(name="price", description="Dollars", parents={"sellers": "negative"}),
        ],
    )


@pytest.mark.parametrize("posted", [None, 50])
def test_pairing_and_clearing(posted):
    base = market(posted_price=posted)
    audit = replace(
        base,
        record=dict(
            **base.record,
            bids=Views("buyers", "order"),
            asks=Views("suppliers", "order")
        ),
    )
    plan = study().bind(audit)
    rows = plan.run().rows["runs"]
    for r in rows:
        assert r["bids"] == rows[0]["bids"] and r["asks"] == rows[0]["asks"]
        assert r["rejections"] == 0
        bids = sorted([v["price"] for v in r["bids"]], reverse=True)
        asks = sorted(v["price"] for v in r["asks"][: r["param.sellers"]])
        q, p = r["quantity"], r["price"]
        assert asks[q - 1] <= p <= bids[q - 1]
        if posted is None:
            assert q == sum(b >= a for b, a in zip(bids, asks))
            assert q == len(bids) or bids[q] <= p
            assert q == len(asks) or asks[q] >= p
        else:
            assert p == posted
            assert q == min(sum(b >= p for b in bids), sum(a <= p for a in asks))


def test_binding_contract():
    s = study()
    sim = market()
    assert s.bind(sim.replicate(3)).run_count == 12
    assert not sim.axes
    with pytest.raises(ValueError, match="missing outcomes"):
        s.bind(replace(sim, record={"quantity": sim.record["quantity"]}))
    with pytest.raises(ValueError, match="population column"):
        s.bind(replace(sim, record={**sim.record, "price": Views("buyers", "order")}))
    with pytest.raises(ValueError, match="Use bind"):
        s.design(None)
    # A non-trading market cannot supply a transaction price.
    rejected = s.bind(market(posted_price=101)).run()
    assert all(r["rejections"] == 1 for r in rejected.rows["runs"])
    with pytest.raises(ValueError, match="Rejected"):
        s.scm.fit(rejected)


def test_constant_outcome_is_exactly_flat():
    scm = Hypothesis(
        "The price falls.", vary={"n": [25, 50, 100, 200]}, measure=["price"]
    ).scm({"price": {"n": "negative"}})
    fit = scm.fit([dict(n=n, price=50) for n in scm.hypothesis.vary["n"]])
    effect = fit.effects.to_dicts()[0]
    assert effect["estimate"] == effect["standard_error"] == 0
    assert fit.predict(n=50) == {"price": 50}


@pytest.mark.skipif(os.getenv("EDSL_TEST_RUST") != "1", reason="requires Rust")
@pytest.mark.parametrize("posted", [None, 50, 101])
def test_compiled_exchange(posted):
    s = study()
    plan = Simulation.from_json(s.bind(market(posted_price=posted)).to_json())
    assert plan.compile(optimize=True).is_typed
    assert plan.run(backend="rust", optimize=True).rows == plan.run().rows
