"""Human surveys with a standalone, aggregate status table per deployment."""

from edsl.sharedstate import SharedState, SharedStateMap


def study_board(machine, state_id):
    states = SharedStateMap(SharedState(board=machine), state_id=state_id)
    return states, states.by("study").board
