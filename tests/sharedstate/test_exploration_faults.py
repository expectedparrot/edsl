"""End-to-end fault injection against the explorer and its replay format."""

import json
from dataclasses import replace

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.examples.shared_state.exploration_faults import (
    award_queue,
    embargo,
    empty_settlement,
    payout,
    quorum,
    review,
    reviewer_dashboard,
    single_seat,
)
from edsl.sharedstate.exploration import explore_machine


@pytest.mark.parametrize(
    ("scenario", "kind", "commands"),
    [
        (single_seat, "invariant_violation", ["claim", "claim"]),
        (payout, "invariant_violation", ["settle"]),
        (quorum, "stuck", ["vote", "vote"]),
        (review, "no_completion_path", ["return"]),
        (reviewer_dashboard, "execution_error", ["allocate", "refresh"]),
        (embargo, "invariant_violation", ["$close"]),
        (award_queue, "invariant_violation", ["$close", "$close"]),
        (empty_settlement, "execution_error", ["$close"]),
    ],
)
def test_cli_finds_fault_replays_it_and_clears_repair(
    tmp_path, scenario, kind, commands
):
    runner = CliRunner()
    machine_file = tmp_path / "machine.json"
    cases_file = tmp_path / "cases.json"
    trace_file = tmp_path / "trace.json"

    def invoke(command, *arguments):
        result = runner.invoke(
            app, ["state", command, "--file", str(machine_file), *arguments]
        )
        body = json.loads(result.output)
        assert not body.get("warnings")
        return result.exit_code, body

    for repaired in (False, True):
        machine, cases, checks = scenario(repaired=repaired)
        machine_file.write_text(machine.to_json())
        cases_file.write_text(json.dumps(cases))
        code, receipt = invoke("validate")
        assert code == 0 and receipt["data"]["locally_executable"]
        options = []
        if "invariant" in checks:
            options.extend(("--invariant", checks["invariant"]))
        if checks.get("check_completion"):
            options.append("--check-completion")
        code, receipt = invoke("explore", "--cases", str(cases_file), *options)
        assert code == 0, receipt
        report = receipt["data"]
        if repaired:
            assert report["coverage"] == "exhausted"
            assert report["findings"] == []
            assert report["completion_reached"]
            if scenario == review:
                assert report["completion_check"] == "passed"
            continue

        assert report["coverage"] == (
            "execution_error" if kind == "execution_error" else "exhausted"
        )
        assert {f["kind"] for f in report["findings"]} == {kind}
        for finding in report["findings"]:
            trace = finding["trace"]
            assert [call.get("command", "$close") for call in trace] == commands
            trace_file.write_text(json.dumps(trace))
            code, replay = invoke("simulate", "--transitions", str(trace_file))
            if kind == "execution_error":
                if scenario == reviewer_dashboard:
                    assert trace[-1]["current"] == {"role": "reviewer"}
                    assert finding["operation"] == "render_view"
                assert code == 5 and "division by zero" in replay["error"]["message"]
                continue
            assert code == 0, replay
            last = replay["data"]["steps"][-1]
            assert last["state"] == report["states"][finding["state"]]["state"]
            if scenario == single_seat:
                assert set(last["state"]["claims"]) == {"A", "B"}
                assert not last["view"]["within_capacity"]
            elif scenario == payout:
                assert last["state"] == {"paid": 0, "escrow": 0}
                assert not last["view"]["conserved"]
            elif scenario == quorum:
                assert set(last["state"]["votes"]) == {"A", "B"}
                assert not last["complete"]
                assert not report["completion_reached"]
            elif scenario == review:
                assert last["state"]["phase"] == "returned"
                assert (
                    report["completion_reached"]
                    and report["completion_check"] == "failed"
                )
                trapped = set(finding["states_without_path"])
                assert {report["states"][i]["state"]["phase"] for i in trapped} == {
                    "returned",
                    "revised",
                }
                assert all(
                    e["target"] in trapped
                    for e in report["edges"]
                    if e["source"] in trapped
                )
            elif scenario == embargo:
                assert last["state"] == {"reviewed": False}
                assert last["closed"] and not last["view"]["publication_allowed"]
                assert last["event"]["status"] == "noop"
            elif scenario == award_queue:
                assert last["closed"] and last["state"]["queue"] == []
                assert not last["view"]["alternate_retained"]


@pytest.mark.parametrize(
    "budget", [{"max_depth": 0}, {"max_states": 3}, {"max_transitions": 2}]
)
def test_truncated_review_has_no_completion_verdict(budget):
    machine, cases, checks = review(repaired=False)
    report = explore_machine(machine, cases, **checks, **budget)
    assert report["completion_check"] == "inconclusive"
    assert report["coverage"] == "truncated"
    assert not any(f["kind"] == "no_completion_path" for f in report["findings"])


def test_failed_view_prevents_a_completion_verdict():
    machine, cases, _ = reviewer_dashboard(repaired=False)
    report = explore_machine(machine, cases, check_completion=True)
    assert report["completion_check"] == "inconclusive"


def test_completion_check_requires_declared_goal():
    machine, cases, checks = review(repaired=False)
    with pytest.raises(ValueError, match="complete_when"):
        explore_machine(replace(machine, complete_when=None), cases, **checks)


def test_one_participant_cannot_expose_a_two_person_booking_fault():
    machine, cases, checks = single_seat(repaired=False)
    report = explore_machine(machine, cases[:1], **checks)
    assert report["coverage"] == "exhausted"
    assert not report["findings"]
