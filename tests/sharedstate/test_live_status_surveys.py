"""Run each serialized survey's machine and check its respondent and public views."""

import json

import pytest

from edsl import Survey
from edsl.examples.shared_state.live_status import (
    mural,
    museum,
    observatory,
    radio,
    tool_library,
)
from edsl.sharedstate.dsl_runtime import default_runtime


class Board:
    def __init__(self, module):
        _, states = module.build_survey()
        self.machine = states.definition.machines["board"]
        self.runtime = default_runtime()
        self.state = self.runtime.initial_state(self.machine)

    def apply(self, command, **inputs):
        result = self.runtime.execute(self.machine, self.state, command, inputs)
        self.state = result.state
        return result.event

    def view(self, person=""):
        return self.runtime.render_view(
            self.machine, self.state, current={"respondent_id": person}
        )


@pytest.mark.parametrize("module", [mural, museum, observatory, radio, tool_library])
def test_survey_round_trip(module):
    survey, _ = module.build_survey()
    serialized = json.loads(json.dumps(survey.to_dict()))
    assert Survey.from_dict(serialized).to_dict() == serialized
    assert serialized["state_steps"]


def test_split_observations_require_a_tiebreaker():
    board = Board(observatory)

    def vote(person, result):
        return board.apply("classify", person=person, target="Cygnus", result=result)

    vote("observer-1", "Pulse")
    assert "Cygnus" not in board.view("observer-1")["options"]
    assert vote("observer-1", "Pulse")["reason_code"] == "repeat_observer"
    vote("observer-2", "No pulse")
    assert "Cygnus" in board.view()["options"]
    vote("observer-3", "Pulse")
    assert vote("observer-4", "No pulse")["reason_code"] == "target_settled"
    assert "Cygnus" not in board.view()["options"]
    assert board.view()["status"]["rows"][0] == {
        "target": "Cygnus",
        "pulse": 2,
        "quiet": 1,
        "result": "Pulse",
    }


def test_normalized_radio_nominations_and_duplicate_ballots():
    board = Board(radio)

    def vote(person, sound):
        return board.apply("support", person=person, sound=sound)

    assert vote("a", "   ")["reason_code"] == "invalid_title"
    assert vote("a", "a" * 81)["reason_code"] == "invalid_title"
    vote("a", " Rain & rails ")
    vote("b", "RAIN & RAILS")
    assert vote("a", "Dawn chorus")["reason_code"] == "already_voted"
    assert "Rain & rails" in board.view()["choices"]
    assert board.view()["status"]["rows"][0] == {"sound": "Rain & rails", "votes": 2}


def test_museum_counts_exposures_separately_from_answers():
    board = Board(museum)
    for person in ["a", "a", "b", "c"]:
        board.apply("allocate", person=person)
    assert (
        board.view("a")["label"]
        == board.view("c")["label"]
        == museum.LABELS["Technical"]
    )
    assert board.view("b")["label"] == museum.LABELS["Story"]
    for _ in range(2):
        board.apply("answer", person="a", choice=museum.ANSWERS[0])
    assert board.view()["status"]["rows"] == [
        {"arm": "Technical", "starts": 2, "answers": 1, "correct": 1, "rate": 100},
        {"arm": "Story", "starts": 1, "answers": 0, "correct": 0, "rate": None},
    ]


def test_a_released_tool_can_be_reserved_by_the_other_borrower():
    board = Board(tool_library)
    tool = tool_library.TOOLS[0]

    def hold(person):
        return board.apply(
            "hold", respondent_id=person, reservation_id=person, slot=tool
        )

    def decide(person, decision):
        return board.apply(
            "decide", respondent_id=person, reservation_id=person, decision=decision
        )

    hold("a")
    assert hold("b")["reason_code"] == "slot_unavailable"
    assert board.view("b")["mine"] == "missing"
    assert board.view("a")["my_tool"] == tool
    assert tool not in board.view()["available"]
    decide("a", "Release")
    assert tool in board.view()["available"]
    hold("b")
    decide("b", "Confirm")
    assert board.view()["status"]["rows"][0] == {"tool": tool, "status": "Reserved"}


def test_eighth_pledged_hour_opens_the_crew_question():
    board = Board(mural)
    for choice in ["3 hours", "3 hours", "1 hour"]:
        board.apply("pledge", choice=choice)
    assert not board.view()["ready"]
    assert board.apply("join", role="Painting")["status"] == "noop"
    board.apply("pledge", choice="1 hour")
    assert board.view()["ready"]
    board.apply("join", role="Painting")
    assert board.view()["status"]["metrics"]["Pledged hours"] == 8
    assert {"crew": "Painting", "people": 1} in board.view()["status"]["rows"]


def test_firefly_pools_complete_distributions_by_bin():
    from edsl.examples.shared_state.live_status import firefly

    survey, _ = firefly.build_survey()
    question = Survey.from_dict(survey.to_dict()).questions[0]
    assert question.question_type == "distribution"
    assert (question.min_value, question.max_value) == (0, 1)
    keys = question.answer_keys
    board = Board(firefly)
    assert all(row["mean"] is None for row in board.view()["status"]["rows"])
    assert (
        board.apply("submit", forecast=dict.fromkeys(keys, 0))["reason_code"]
        == "mass_must_sum_to_one"
    )
    # Opposite ends of the unit interval preserve both peaks in the group mean.
    for endpoint in (keys[0], keys[-1]):
        ballot = {key: float(key == endpoint) for key in reversed(keys)}
        board.apply("submit", forecast=ballot)
    view = board.view()["status"]
    assert view["metrics"] == {"Forecasts": 2}
    assert view["rows"][0] == {
        "left": 0,
        "right": 0.1,
        "individuals": [1, 0],
        "mean": 0.5,
    }
    assert view["rows"][-1] == {
        "left": 0.9,
        "right": 1,
        "individuals": [0, 1],
        "mean": 0.5,
    }
    assert sum(row["mean"] for row in view["rows"]) == 1


def test_meeting_poll_preserves_slots_and_other_participants_on_replacement():
    from edsl.coop.coop_humanize_schema import validate_humanize_schema
    from edsl.examples.shared_state.live_status import when_to_meet
    from edsl.sharedstate import Machine

    slots = ["Tuesday morning", "Wednesday afternoon"]
    survey, states = when_to_meet.build_survey(slots)
    survey = Survey.from_dict(json.loads(json.dumps(survey.to_dict())))
    assert survey["availability"].question_type == "matrix"
    assert survey["availability"].question_items == slots
    validate_humanize_schema(survey, when_to_meet.humanize_schema())
    machine = Machine.from_dict(
        json.loads(json.dumps(states.definition.machines["board"].to_dict()))
    )
    runtime = default_runtime()
    state = runtime.initial_state(machine)
    for who, ballot in [
        ("a", {"0": 1, "1": 2}),
        ("b", dict(zip(slots, ["OK", "Possible"]))),
        ("a", dict(zip(slots, ["No", "OK"]))),
    ]:
        state = runtime.execute(
            machine,
            state,
            "respond",
            {
                "who": who,
                "label": "Alex",
                "answer": ballot,
            },
        ).state
    view = runtime.render_view(machine, state)
    assert view["status"]["metrics"] == {"Respondents": 2}
    assert view["people"] == [
        {"name": "Alex", "times": dict(zip(slots, ["No", "OK"]))},
        {"name": "Alex", "times": dict(zip(slots, ["OK", "Possible"]))},
    ]


def test_meeting_grid_publishes_counts_at_their_coordinates():
    from edsl.coop.coop_humanize_schema import validate_humanize_schema
    from edsl.examples.shared_state.live_status.when_to_meet import build_grid_poll

    survey, schema = build_grid_poll(
        ["Mon", "Tue"], ["AM", "PM"], live_results_slug="meet"
    )
    survey = Survey.from_dict(json.loads(json.dumps(survey.to_dict())))
    validate_humanize_schema(survey, schema)
    assert schema["survey"] == {"show_live_results": True, "live_results_slug": "meet"}
    assert schema["questions"]["availability"]["format"]["grid"]["items"] == [
        ["Mon AM", "Tue AM"],
        ["Mon PM", "Tue PM"],
    ]
    machine = survey._state_reads["availability"][0].definition.machines["board"]
    runtime = default_runtime()
    state = runtime.initial_state(machine)
    empty = runtime.render_view(machine, state)["status"]
    assert empty["metrics"] == {"Respondents": 0}
    assert empty["rows"][0]["day_0"] == "0 OK · 0 Possible · 0 No"
    ballot = {"Tue PM": "Possible", "Mon PM": "OK", "Tue AM": "No", "Mon AM": "OK"}
    state = runtime.execute(
        machine, state, "respond", {"who": "a", "label": "Sam", "answer": ballot}
    ).state
    status = runtime.render_view(machine, state)["status"]
    assert status["metrics"] == {"Respondents": 1}
    assert status["rows"] == [
        {
            "time": "AM",
            "day_0": "1 OK · 0 Possible · 0 No",
            "day_1": "0 OK · 0 Possible · 1 No",
        },
        {
            "time": "PM",
            "day_0": "1 OK · 0 Possible · 0 No",
            "day_1": "0 OK · 1 Possible · 0 No",
        },
    ]


def test_meeting_grid_can_publish_display_names_without_respondent_ids():
    from edsl.examples.shared_state.live_status.when_to_meet import build_grid_poll

    survey, _ = build_grid_poll(["Tue", "Wed"], ["AM", "PM"], publish_respondents=True)
    assert "Anyone with the link" in survey["display_name"].question_text
    machine = survey._state_reads["availability"][0].definition.machines["board"]
    runtime = default_runtime()
    state = runtime.initial_state(machine)
    slots = {"Tue AM": "OK", "Tue PM": "Possible", "Wed AM": "No", "Wed PM": "OK"}
    state = runtime.execute(
        machine,
        state,
        "respond",
        {"who": "private-id", "label": "Reviewer", "answer": slots},
    ).state
    status = runtime.render_view(machine, state)["status"]
    assert list(slots) == [col["label"] for col in status["columns"][1:]]
    assert list(status["rows"][0].values()) == ["Reviewer", *slots.values()]
    assert "private-id" not in json.dumps(status)
    assert status["choice_matrix"]["negative"] == "No"
