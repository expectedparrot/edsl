"""Optional local chess transition. The board determines legality, never the UI."""

from importlib.util import find_spec

from .exceptions import CommandRejected

AVAILABLE = find_spec("chess") is not None


def position(board, repetitions):
    import chess

    outcome = board.outcome()
    fen = board.fen()
    key = " ".join(fen.split()[:4])
    repetitions[key] = repetitions.get(key, 0) + 1
    result = ""
    if outcome:
        reason = outcome.termination.name.replace("_", " ").lower()
        if outcome.winner is None:
            result = f"Draw · {reason}"
        else:
            winner = "White" if outcome.winner == chess.WHITE else "Black"
            result = f"{winner} wins by {reason}"
    elif repetitions[key] >= 5:
        result = "Draw · fivefold repetition"
    return dict(
        fen=fen,
        side="White" if board.turn else "Black",
        legal=[] if result else sorted(m.uci() for m in board.legal_moves),
        check=board.is_check(),
        result=result,
        repetitions=repetitions,
    )


def play_move(state, inputs, constants):
    import chess

    if state["result"]:
        raise CommandRejected("game_over")
    if inputs["turn"] != len(state["moves"]):
        raise CommandRejected("stale_turn")
    board = chess.Board(state["fen"])
    if inputs["side"] != ("White" if board.turn else "Black"):
        raise CommandRejected("wrong_side")
    try:
        move = chess.Move.from_uci(inputs["move"])
    except ValueError:
        raise CommandRejected("illegal_move") from None
    if move not in board.legal_moves:
        raise CommandRejected("illegal_move")
    state["moves"].append(board.san(move))
    state["last_move"] = move.uci()
    board.push(move)
    state.update(position(board, state["repetitions"]))
