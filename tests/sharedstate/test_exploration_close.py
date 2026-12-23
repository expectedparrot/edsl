"""Compare local explicit-close replays to persisted SQLite writes and reads."""

from dataclasses import replace
import json

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.examples.shared_state.exploration_faults import (
    award_queue,
    embargo,
    empty_settlement,
)
from edsl.sharedstate import (
    Command,
    SharedState,
    SharedStateMap,
    SQLiteStateBackend,
    current_value,
    resolve_read,
    resolve_write,
)
from edsl.sharedstate.exploration import explore_machine
from edsl.sharedstate.steps import StepContext


@pytest.mark.parametrize(
    "scenario, sequence",
    [
        (embargo, ["close", "approve", "close"]),
        (award_queue, ["close", "close"]),
        (empty_settlement, ["claim", "close"]),
        (empty_settlement, ["close"]),
    ],
)
@pytest.mark.parametrize("repaired", [True, False])
def test_close_trace_matches_sqlite(tmp_path, scenario, sequence, repaired):
    machine, _, _ = scenario(repaired=repaired)
    machine = replace(
        machine, view={**machine.view, "published": current_value("closed", False)}
    )
    machine_file = tmp_path / "machine.json"
    trace_file = tmp_path / "trace.json"
    machine_file.write_text(machine.to_json())
    cases = [
        {"operation": "close"} if name == "close" else {"command": name}
        for name in sequence
    ]
    trace_file.write_text(json.dumps(cases))
    result = CliRunner().invoke(
        app,
        [
            "state",
            "simulate",
            "--file",
            str(machine_file),
            "--transitions",
            str(trace_file),
            "--diagram",
        ],
    )
    replay = json.loads(result.output)
    spaces = SharedStateMap(SharedState(target=machine))
    handle = spaces.by("scope").target
    backend = SQLiteStateBackend(spaces, tmp_path / "state.sqlite")
    for i, name in enumerate(sequence):
        context = StepContext({}, str(i))
        step = handle.close() if name == "close" else handle.command(name)
        operation = resolve_write(step, context)
        if scenario == empty_settlement and name == "close" and i == 0 and not repaired:
            assert result.exit_code == 5
            assert "division by zero" in replay["error"]["message"]
            with pytest.raises(ZeroDivisionError):
                backend.apply(operation)
            assert backend.snapshot("scope").version == 0
            return

        assert result.exit_code == 0, result.output
        observed = replay["data"]["steps"][i]
        previous = backend.snapshot("scope").state["target"]
        outcome = backend.apply(operation)
        persisted = backend.snapshot("scope").state["target"]
        view = backend.read(resolve_read(handle.read(), context)).value
        assert (outcome.status, outcome.reason_code) == (
            observed["event"]["status"],
            observed["event"]["reason_code"],
        )
        assert persisted == observed["state"] and view == observed["view"]
        assert observed["closed"] == view["published"]
        if outcome.status == "rejected":
            assert persisted == previous
            if scenario == empty_settlement:
                assert not observed["closed"] and persisted["settled"] is False
            elif scenario == award_queue:
                assert observed["closed"] and persisted["queue"] == ["alternate"]
    if any(step["closed"] for step in replay["data"]["steps"]):
        assert (
            "(open)" in replay["data"]["diagram"]
            and "(closed)" in replay["data"]["diagram"]
        )


def test_close_distinguishes_states_with_identical_fields_and_preserves_named_commands():
    machine, _, _ = embargo(repaired=False)
    machine = replace(machine, commands={"$close": Command({}, ())})
    report = explore_machine(machine, [{"command": "$close"}, {"operation": "close"}])
    assert [node["closed"] for node in report["states"]] == [False, True]
    assert report["states"][0]["state"] == report["states"][1]["state"]
    assert [edge["target"] for edge in report["edges"][:2]] == [0, 1]


@pytest.mark.parametrize(
    "case",
    [
        {"command": "approve", "operation": "close"},
        {"operation": "close", "inputs": {"unexpected": True}},
        {"operation": "typo"},
    ],
)
def test_malformed_close_fails_before_execution(case):
    machine, _, _ = embargo(repaired=False)
    with pytest.raises(ValueError, match="explicit close"):
        explore_machine(machine, [case])


def test_shipped_second_price_auction_matches_independent_settlement_rules():
    from edsl.examples.shared_state.machine_primitives.second_price_auction import (
        build_machine,
    )

    funds = {"A": 100, "B": 100}
    machine = build_machine(balances=funds, reserve=40)
    cases = [
        {
            "command": "submit",
            "inputs": {"bidder_id": bidder, "bids": bids},
            "current": {"bidder_id": bidder},
        }
        for bidder, alternatives in [("A", [[90], [30]]), ("B", [[70], []])]
        for bids in alternatives
    ]
    cases.extend([{"command": "settle_if_ready"}, {"operation": "close"}])
    report = explore_machine(machine, cases, check_completion=True)
    assert report["coverage"] == "exhausted" and report["completion_check"] == "passed"
    assert not report["findings"]
    prices = set()
    for node in report["states"]:
        book = node["state"]["auction"]
        assert sum(book["cash"].values()) + book["seller_cash"] == sum(funds.values())
        assert sum(book["allocations"].values()) + book["remaining"] == 1
        if book["settled"]:
            eligible = sorted(
                [
                    (price, who)
                    for who, bids in book["bids"].items()
                    for price in bids
                    if price >= 40
                ],
                reverse=True,
            )
            winner = eligible[0][1] if eligible else None
            price = (
                None if not eligible else eligible[1][0] if len(eligible) > 1 else 40
            )
            assert book["price"] == price and book["seller_cash"] == (price or 0)
            prices.add(price)
            for who, initial_cash in funds.items():
                assert book["allocations"][who] == int(who == winner)
                assert book["payments"][who] == (price if who == winner else 0)
                assert book["cash"][who] == initial_cash - book["payments"][who]
    assert prices == {None, 40, 70}
    for edge in report["edges"]:
        before = report["states"][edge["source"]]["state"]
        if before["auction"]["settled"]:
            assert report["states"][edge["target"]]["state"] == before
