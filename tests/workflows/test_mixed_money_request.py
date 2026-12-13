"""Exercise the same workflow used for model matches with deterministic local players."""

import json

import pytest

from edsl.examples.shared_state import money_request as game
from edsl.sharedstate import Runtime
from edsl.workflows import WorkflowExperiment


def mass(request):
    return {label: int(label == str(request)) for label in game.LABELS}


def play(order):
    machine = game.build_machine("replay")
    runtime = Runtime()
    state = runtime.initial_state(machine)
    choices = {
        "A": dict.fromkeys(game.LABELS, 0.1),
        "B": dict.fromkeys(game.LABELS, 0.1),
    }
    for period in range(1, 21):
        for player in order:
            result = runtime.execute(
                machine,
                state,
                "submit",
                dict(player=player, period=period, mix=choices[player]),
            )
            state = result.state
            if player == order[0]:
                other = runtime.render_view(machine, state, current={"role": order[1]})
                assert len(other["history"]) == len(other["own"]) == period - 1
    assert runtime.complete(machine, state)
    return state


def test_sealed_draws_ignore_arrival_order():
    result = play("AB")
    assert result == play("BA")
    assert any(r["A"] != r["B"] for r in result["history"])
    assert len({r["A"] for r in result["history"]}) > 1


@pytest.mark.parametrize(
    "a,b,pa,pb",
    [
        (19, 20, 39, 20),
        (11, 12, 31, 12),
        (12, 11, 12, 31),
        (20, 20, 20, 20),
        (20, 11, 20, 11),
    ],
)
def test_bonus_and_duplicates(a, b, pa, pb):
    m = game.build_machine("test", 1)
    rt = Runtime()
    s = rt.initial_state(m)

    def submit(player, report):
        return rt.execute(
            m, s, "submit", {"player": player, "period": 1, "mix": report}
        )

    assert (
        submit("A", dict.fromkeys(game.LABELS, 0.09)).event["reason_code"]
        == "invalid_mass"
    )
    rejected = submit("A", mass(a))
    assert rejected.event["reason_code"] == "pure_strategy"
    assert rejected.state == s

    def mixed(request):
        mix = dict.fromkeys(game.LABELS, 0.0)
        mix[str(request)] = 0.99
        mix["11" if request != 11 else "12"] = 0.01
        return mix

    s = submit("A", mixed(a)).state
    assert submit("A", mass(b)).event["reason_code"] == "already_submitted"
    assert rt.render_view(m, s, current={"role": "B"}) == {"history": [], "own": []}
    s = submit("B", mixed(b)).state
    assert s["history"] == [dict(round=1, A=a, B=b, payoff_A=pa, payoff_B=pb)]
    assert submit("B", mass(b)).event["reason_code"] == "wrong_round"


def test_prompt_privacy_and_final_receipt(tmp_path):
    match = game.build_experiment(*game.test_players(), rounds=2, seed="hidden-seed")
    match = WorkflowExperiment.from_dict(match.to_dict())
    assert match.run(tmp_path)["completed_items"] == 6
    rows = game.outcomes(tmp_path)
    assert len(rows) == 2
    calls = [
        json.loads(line)
        for line in (tmp_path / "model-calls.jsonl").read_text().splitlines()
    ]
    for call in calls:
        p = call["participant"]
        n = ["round-1", "round-2", "results"].index(call["step"])
        prompt = json.dumps(call["result"]["prompt"])
        if call["step"] != "results":
            assert "at least 2 different outcomes" in prompt
            assert "Example of the required format" not in prompt
        assert "hidden-seed" not in prompt
        assert prompt.count("Your own distribution:") == n
        assert ("'19': 0.25" if p == "A" else "'19': 0.45") not in prompt
        for row in rows[:n]:
            assert f"A requested {row['A']}, earned {row['payoff_A']}" in prompt
            assert f"B requested {row['B']}, earned {row['payoff_B']}" in prompt
    game.export_results(tmp_path)
    assert (tmp_path / "rounds.csv").read_text().splitlines()[
        0
    ] == "round,A,B,payoff_A,payoff_B"
    replay = (tmp_path / "replay.html").read_text()
    assert "hidden-seed" not in replay
    assert json.dumps(rows) in replay
    assert "0.45" not in replay and "0.25" not in replay
    private = (tmp_path / "private" / "strategies.html").read_text()
    assert "hidden-seed" not in private
    assert "__MATCH__" not in private
    assert "0.45" in private and "0.25" in private


def test_scripted_opponents():
    from edsl.examples.shared_state.money_request_scripted import opponent

    nash = opponent("nash", [])
    assert sum(nash.values()) == pytest.approx(1)
    assert [x + 20 * nash.get(str(x + 1), 0) for x in range(11, 21)] == [
        11,
        12,
        13,
        19,
        20,
        20,
        20,
        20,
        20,
        20,
    ]
    assert opponent("fixed19", []) == mass(19)
    assert opponent("empirical", []) == mass(20)
    assert opponent("empirical", [{"A": 19}]) == mass(18)
    assert opponent("empirical", [{"A": 11}] * 19 + [{"A": 20}]) == mass(20)
    assert opponent("empirical", [{"A": 20}, {"A": 19}]) == mass(19)
    with pytest.raises(ValueError):
        opponent("unknown", [])


def test_script_only_exempts_b():
    machine = game.build_machine("test", 1, scripted_b=True)
    rt = Runtime()
    state = rt.initial_state(machine)
    for player in "AB":
        result = rt.execute(
            machine, state, "submit", dict(player=player, period=1, mix=mass(19))
        )
        if player == "A":
            assert result.event["reason_code"] == "pure_strategy"
        else:
            assert result.state["pending"] == {"B": 19}


def test_scripted_match_resumes_without_replaying(tmp_path):
    from edsl.examples.shared_state.money_request_scripted import run

    spec = game.test_players()[0]
    run(tmp_path, spec, "fixed19")
    state = json.loads((tmp_path / "complete.json").read_text())
    assert len(state["history"]) == 20
    assert all(r["B"] == 19 for r in state["history"])
    p = tmp_path / "01.json"
    first = p.stat().st_mtime_ns
    run(tmp_path, spec, "fixed19")
    assert first == p.stat().st_mtime_ns
    assert state == json.loads((tmp_path / "complete.json").read_text())
    with pytest.raises(ValueError):
        run(tmp_path, spec, "empirical")
