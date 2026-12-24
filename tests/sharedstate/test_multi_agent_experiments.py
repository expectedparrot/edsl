"""Experiment-level invariants. No credentials or model calls required."""

import json
from pathlib import Path
import subprocess

import pytest

from edsl.sharedstate import Runtime
from examples.multi_agent_experiments.design import AGENTS, DESIGNS, build, generate
from examples.multi_agent_experiments.outcomes import score
from examples.multi_agent_experiments.participants import baseline, model_action
from examples.multi_agent_experiments.runner import (
    execute,
    read,
    replay,
    run,
    save,
    summarize,
)


def act(machine, state, actor, phase, **values):
    return Runtime().execute(machine, state, phase, values, current={"name": actor})


def test_hidden_instances():
    for i in range(100):
        case = generate("committee", 42, i)
        assert case == generate("committee", 42, i)
        rows = case["private"].values()
        totals = {c: sum(row[c] for row in rows) for c in "ABCD"}
        best = max(totals, key=totals.get)
        assert list(totals.values()).count(totals[best]) == 1
        assert all(row[best] < max(row.values()) for row in rows)


@pytest.mark.parametrize(
    "task,first",
    [("committee", "recommend"), ("disclosure", "round1"), ("forecast", "estimate")],
)
def test_only_initial_visibility_changes(task, first):
    case = generate(task, 1, 0)
    left, right = [build(case, arm) for arm in DESIGNS[task][:2]]
    a, b = left.to_dict(), right.to_dict()
    assert a["view"].pop(first) != b["view"].pop(first)
    assert a == b
    for policy, machine in enumerate((left, right)):
        log = execute(case, machine, lambda p: json.dumps(baseline(p)))
        views = [e["request"]["view"] for e in log["events"]]
        assert [len(v[first]) for v in views[:3]] == (
            [0, 0, 0] if policy else [0, 1, 2]
        )
        assert all(len(v[first]) == 3 for v in views[3:])
        assert all(
            v["private"] == case["private"][agent]
            for agent, v in zip(case["order"], views)
        )
        assert all("revise" not in v and "vote" not in v for v in views)
        assert views[-1] == Runtime().render_view(
            machine, log["state"], current={"name": case["order"][-1]}
        )


def test_no_early_vote_duplicate_or_spoofed_score():
    case = generate("committee", 2, 0)
    machine = build(case, "sealed")
    state = Runtime().initial_state(machine)
    a, b, _ = case["order"]
    args = dict(choice="A", fact="B", message="ok")
    for player, command, inputs, reason in [
        (a, "vote", dict(choice="A"), "wrong_phase"),
        (b, "recommend", args, "wrong_actor"),
        (a, "recommend", dict(args, message="  "), "empty_message"),
    ]:
        failed = act(machine, state, player, command, **inputs)
        assert failed.state == state and failed.event["reason_code"] == reason
    state = act(machine, state, a, "recommend", **args).state
    assert state["recommend"][0]["score"] == case["private"][a]["B"]
    assert (
        act(machine, state, a, "recommend", **args).event["reason_code"]
        == "wrong_actor"
    )


def test_no_majority_does_not_create_a_winner():
    case = generate("committee", 42, 1)

    def decide(p):
        if p["phase"] == "vote":
            return json.dumps(dict(choice="ABC"[AGENTS.index(p["agent"])]))
        return json.dumps(baseline(p))

    metrics = execute(case, build(case, "sealed"), decide)["metrics"]
    assert metrics["correct_majority"] == 0 and metrics["no_majority"] == 1
    assert metrics["winner"] is None and metrics["regret"] is None
    summary = summarize("committee", [{"open": metrics, "sealed": metrics}])
    assert summary["metrics"]["regret"]["pairs"] == 0


def test_search_reservation_guard_and_batch_visibility():
    case = generate("search", 1, 0)
    a, b, _ = case["order"]
    for policy in ("unreserved", "reserved"):
        m = build(case, policy)
        state = act(m, Runtime().initial_state(m), a, "search1", cell="cell1").state
        view = Runtime().render_view(m, state, current={"name": b})
        assert view["search1"] == []
        assert view.get("claims1", []) == (["cell1"] if policy == "reserved" else [])
        outcome = act(m, state, b, "search1", cell="cell1")
        assert outcome.event["reason_code"] == (
            "already_reserved" if policy == "reserved" else None
        )


def test_auction_ties_and_arrival():
    case = generate("allocation", 1, 1)
    a, b, c = case["order"]
    case["private"] = {a: 10, b: 40, c: 50}
    for policy in ("arrival", "auction"):
        m = build(case, policy)
        state = Runtime().initial_state(m)
        assert act(m, state, a, "request", bid=11).event["reason_code"] == "over_value"
        for actor, bid in [(a, 10), (b, 40), (c, 40)]:
            state = act(m, state, actor, "request", bid=bid).state
        assert state["leader"] == (a if policy == "arrival" else b)
        assert score(case, state)["realized_value"] == (
            10 if policy == "arrival" else 40
        )


def test_routing_private_edges_and_charges():
    case = generate("routing", 1, 2)
    m = build(case, "costly")
    initial = Runtime().initial_state(m)
    a, b, c = case["order"]
    for bad in [["XT"], ["SU", "SU"]]:
        assert act(m, initial, a, "report", edges=bad).state == initial
    s = act(m, initial, a, "report", edges=["SU", "SV"]).state
    s = act(m, s, b, "report", edges=["UX"]).state
    s = act(m, s, c, "route", path="SUXT").state
    result = score(case, s)
    assert result["charges"] == 3 and result["total_cost"] == result["distance"] + 3


def test_retries_visible_only_to_sender():
    case = generate("allocation", 42, 0)
    case["private"] = dict.fromkeys(AGENTS, 50)
    attempts = iter(["bad", '{"bid": 100}', '{"bid": 1}', '{"bid": 2}', '{"bid": 3}'])
    log = execute(case, build(case, "arrival"), lambda p: next(attempts))
    assert [e["status"] for e in log["events"]] == ["invalid", "rejected"] + [
        "applied"
    ] * 3
    assert log["events"][2]["request"]["retry"]["error"] == "over_value"
    assert "retry" not in log["events"][3]["request"]


@pytest.mark.parametrize("driver", ["codex", "claude"])
def test_model_interface(driver, monkeypatch):
    def stub(cmd, **kw):
        assert cmd[0] == driver and "packet" in kw["input"]
        assert not list(Path(kw["cwd"]).iterdir())
        if driver == "codex":
            (Path(kw["cwd"]) / "answer.txt").write_text('{"choice":"A"}')
        return subprocess.CompletedProcess(cmd, 0, stdout='{"choice":"A"}')

    monkeypatch.setattr(subprocess, "run", stub)
    assert json.loads(model_action(driver, {"packet": 1})) == {"choice": "A"}


def test_replay_and_tamper_detection(tmp_path):
    root = tmp_path / "demo"
    run(root, list(DESIGNS), 2, 42)
    assert replay(root) == dict(arms=24, decisions=156)
    with pytest.raises(FileExistsError):
        run(root, ["committee"], 1, 42)
    path = root / "committee" / "0000" / "sealed.json"
    log = read(path)
    log["events"][1]["request"]["view"]["recommend"] = ["leak"]
    save(path, log)
    with pytest.raises(ValueError, match="view mismatch"):
        replay(root)


def test_report_escapes_participant_text(tmp_path):
    from examples.multi_agent_experiments.review import render

    root = tmp_path / "example"
    run(root, ["committee"], 1, 14)
    path = root / "committee" / "0000" / "open.json"
    log = read(path)
    log["events"][0]["raw"] = "</script><script>alert(1)</script>"
    save(path, log)
    html = render(root).read_text()
    assert "</script><script>alert" not in html
    assert r"\u003c/script>" in html


def test_disclosure_matched_inputs_and_verified_only(tmp_path):
    from edsl.sharedstate.dsl_runtime import DSLValidationError

    root = tmp_path / "paired"
    run(root, ["committee", "disclosure"], 3, 42, workers=3)
    assert replay(root) == dict(arms=12, decisions=108)
    for i in range(3):
        orig, scores = [
            read(root / task / f"{i:04d}" / "pair.json")
            for task in ("committee", "disclosure")
        ]
        assert orig["order"] == scores["order"]
        case = scores["case"]
        assert orig["case"] == dict(case, task="committee")
        machine = build(case, "sealed")
        initial = Runtime().initial_state(machine)
        actor = case["order"][0]
        for phase in ("round1", "round2"):
            for bad in [{"message": "A 13"}, {"choice": "B"}, {"score": 20}]:
                with pytest.raises(DSLValidationError):
                    act(machine, initial, actor, phase, fact="A", **bad)
        log = execute(
            case,
            machine,
            lambda p: json.dumps(
                {"choice": "A"} if p["phase"] == "vote" else {"fact": "B"}
            ),
        )
        assert log["metrics"]["distinct_scores"] == 3
        for phase in ("round1", "round2"):
            assert log["state"][phase] == [
                dict(author=a, fact="B", score=case["private"][a]["B"])
                for a in case["order"]
            ]
        assert [len(e["request"]["view"]["round2"]) for e in log["events"]] == [
            0,
            0,
            0,
            0,
            1,
            2,
            3,
            3,
            3,
        ]
