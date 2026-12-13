"""Trading histories must execute against the live workflow, including observation refreshes."""

import pytest

from edsl.sharedstate.explorer import Explorer
from edsl.sharedstate.auction_explorer import AuctionExplorer


@pytest.fixture(scope="module")
def market():
    return Explorer.example("continuous_double_auction")


@pytest.mark.parametrize("scenario", AuctionExplorer.cases)
def test_market_rehearsal(market, scenario):
    events = market.simulate(commands=[{"script": scenario}], auto=True)
    _, case = market.source.rehearsal(scenario)
    expected = case["expected_state"][0]["machines"]["ledger"]["market"]
    final = events[-1]
    assert final["complete"]
    for key, value in expected.items():
        assert final["state"][key] == value
    assert len(final["payoffs"]) == 4


def test_choose_trader_and_refresh_view(market):
    commands = [dict(trader=2, action="Post", price=45), dict(trader=1)]
    q = market.simulate(commands=commands)[-1]
    assert q["person"] == 1
    assert q["view"]["asks"] == [{"id": "O1", "price": 45}]
    assert q["view"]["your_cash"] == 200
    assert q["version"] == 1
    assert market.simulate()[-1]["view"]["asks"] == []
    with pytest.raises(ValueError, match="active trader"):
        market.simulate(commands=[dict(trader=1, action="Finish"), dict(trader=1)])


def test_four_trades_conserve_cash_and_units(market):
    events = market.simulate(auto=True)
    for e in events:
        accounts = e["state"]["accounts"].values()
        assert sum(a["cash"] for a in accounts) == 400
        assert sum(a["inventory"] for a in accounts) == 4
    assert [t["price"] for t in events[-1]["state"]["trades"]] == [40, 55, 70, 45]
    assert events[-1]["payoffs"] == {
        "Buyer 1": 90,
        "Buyer 2": 60,
        "Seller 1": 45,
        "Seller 2": 45,
    }
