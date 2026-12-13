"""Integration coverage for the optional chess example."""

import pytest

from edsl.sharedstate.dsl_runtime import default_runtime
from edsl.sharedstate.explorer import Explorer

pytest.importorskip("chess")


def test_scripted_game_stops_at_mate():
    events = Explorer.example("chess_game").simulate(auto=True)
    questions = [e for e in events if e["kind"] == "question"]
    assert [e["person"] for e in questions] == list(range(7))
    assert [e["state"]["side"] for e in questions] == ["White", "Black"] * 3 + ["White"]
    assert all(e["answer"] in e["options"] for e in questions)
    assert events[-1]["complete"]
    assert events[-1]["state"]["moves"][-1] == "Qxf7#"
    assert events[-1]["state"]["result"] == "White wins by checkmate"


def play(runtime, spec, state, move, **override):
    inputs = dict(turn=len(state["moves"]), side=state["side"], move=move)
    return runtime.execute(spec, state, "play", inputs | override)


def test_turn_rejections_preserve_position():
    from edsl.examples.shared_state.chess_game import build_machine

    r, spec = default_runtime(), build_machine()
    start = r.initial_state(spec)
    for move, override, code in [
        ("e2e5", {}, "illegal_move"),
        ("0000", {}, "illegal_move"),
        ("e2e4", {"side": "Black"}, "wrong_side"),
        ("e2e4", {"turn": 2}, "stale_turn"),
    ]:
        rejected = play(r, spec, start, move, **override)
        assert rejected.event["reason_code"] == code
        assert rejected.state == start
    second = play(r, spec, start, "e2e4").state
    assert second["side"] == "Black"
    assert play(r, spec, second, "e7e5", turn=0).event["reason_code"] == "stale_turn"


@pytest.mark.parametrize(
    "moves, expected",
    [
        ("f2f3 e7e5 g2g4 d8h4", "Black wins by checkmate"),
        ("g1f3 g8f6 f3g1 f6g8 " * 4, "Draw · fivefold repetition"),
    ],
)
def test_terminal_positions(moves, expected):
    from edsl.examples.shared_state.chess_game import build_machine

    r, spec = default_runtime(), build_machine()
    state = r.initial_state(spec)
    for move in moves.split():
        assert move in state["legal"]
        state = play(r, spec, state, move).state
    assert state["result"] == expected and not state["legal"]
    assert play(r, spec, state, "e2e4").event["reason_code"] == "game_over"
