"""One respondent per ply. Install chess==1.11.2, then ep state explore --example chess_game."""

from edsl import Agent, AgentList, InterviewSchedule, QuestionMultipleChoice, Survey
from edsl.sharedstate import (
    Command,
    Machine,
    SharedState,
    SharedStateMap,
    StateType,
    algorithm,
    arg,
    current,
    field,
    state_field,
)
from edsl.sharedstate.chess_rules import position


def build_machine():
    import chess

    initial = position(chess.Board(), {})
    text = StateType.text()
    types = {
        "fen": text,
        "side": text,
        "legal": StateType.sequence(text),
        "check": StateType.boolean(),
        "result": text,
        "repetitions": StateType.map(text, StateType.integer(minimum=1)),
        "moves": StateType.sequence(text),
        "last_move": text,
    }
    initial.update(moves=[], last_move="")
    inputs = {"turn": StateType.integer(minimum=0), "side": text, "move": text}
    return Machine(
        name="ChessGame",
        constants={},
        fields={key: state_field(t, initial[key]) for key, t in types.items()},
        commands={
            "play": Command(
                inputs=inputs,
                effects=(algorithm("chess_move", **{k: arg(k) for k in inputs}),),
            )
        },
        view={k: field(k) for k in types if k != "repetitions"},
        complete_when=field("result") != "",
        algorithms=("chess_move@1",),
    )


def build_survey(*, state_id=None):
    states = SharedStateMap(SharedState(game=build_machine()), state_id=state_id)
    game = states.by(current.agent.game_id).game
    move = QuestionMultipleChoice(
        question_name="move",
        question_text=(
            "You play {{ shared_state.game.side }}. "
            "{% if shared_state.game.check %}You are in check. {% endif %}"
            "Choose one legal move. Position (FEN) {{ shared_state.game.fen }}"
        ),
        question_options="{{ shared_state.game.legal }}",
    )
    survey = Survey(
        [
            game.read(),
            move,
            game.play(
                turn=current.agent.turn, side=current.agent.role, move=move.answer
            ),
        ]
    )
    schedule = InterviewSchedule.grouped_round_robin(
        "game_id", "turn", stop_when=game.is_complete()
    )
    return survey, states, schedule


def demo_agents(count=80):
    return AgentList(
        [
            Agent(
                traits=dict(
                    respondent_id=f"Player {i + 1}",
                    game_id="Table 1",
                    turn=i,
                    role="Black" if i % 2 else "White",
                )
            )
            for i in range(count)
        ]
    )


def demo_answer(self, question, scenario):
    # Scholar's mate from the opening position. Keep deviations legal.
    line = ("e2e4", "e7e5", "f1c4", "b8c6", "d1h5", "g8f6", "h5f7")
    i = self.traits["turn"]
    choices = question.question_options
    return line[i] if i < len(line) and line[i] in choices else choices[0]
