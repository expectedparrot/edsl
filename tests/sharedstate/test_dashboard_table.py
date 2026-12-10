import pytest

from edsl.examples.shared_state.average_ranks import OPTIONS, build_survey
from edsl.sharedstate import (
    Machine,
    SharedStateAuthoringError,
    arg,
    current_value,
    dashboard_table,
)
from edsl.sharedstate.dsl_runtime import default_runtime


def test_rank_dashboard_round_trip_and_ties():
    survey, states = build_survey()
    assert survey.from_dict(survey.to_dict()).to_dict() == survey.to_dict()
    machine = Machine.from_dict(states.definition.machines["priorities"].to_dict())
    runtime = default_runtime()
    state = runtime.initial_state(machine)
    table = runtime.render_view(machine, state)["leaderboard"]
    assert table["metrics"] == {"Ballots counted": 0}
    assert all(row["average"] is None for row in table["rows"])
    for ballot in [OPTIONS, [OPTIONS[i] for i in (1, 2, 0, 3)]]:
        state = runtime.execute(machine, state, "vote", {"ranking": ballot}).state
    table = runtime.render_view(machine, state)["leaderboard"]
    assert table["metrics"] == {"Ballots counted": 2}
    assert table["rows"] == [
        {"option": OPTIONS[1], "average": 1.5},
        {"option": OPTIONS[0], "average": 2},
        {"option": OPTIONS[2], "average": 2.5},
        {"option": OPTIONS[3], "average": 4},
    ]
    with pytest.raises(ValueError, match="rank every"):
        runtime.execute(machine, state, "vote", {"ranking": [OPTIONS[0]] * 4})
    initial = runtime.initial_state(machine)
    for ballot in [OPTIONS, list(reversed(OPTIONS))]:
        initial = runtime.execute(machine, initial, "vote", {"ranking": ballot}).state
    tied = runtime.render_view(machine, initial)["leaderboard"]
    assert tied["rows"] == [
        {"option": label, "average": 2.5} for label in sorted(OPTIONS)
    ]


@pytest.mark.parametrize("value", [current_value("respondent_id"), arg("ranking")])
def test_dashboard_table_rejects_participant_context(value):
    with pytest.raises(SharedStateAuthoringError, match="respondent"):
        dashboard_table("Votes", columns={"n": "Count"}, rows=[{"n": value}])
