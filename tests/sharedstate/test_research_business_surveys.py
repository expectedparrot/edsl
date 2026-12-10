"""Rehearse the ten skill recipes through saved surveys and distinct interviews."""

from uuid import uuid4

import pytest

from edsl import Agent, Model, Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.examples.shared_state import average_ranks
from edsl.examples.shared_state.live_status import (
    invoice_review,
    museum,
    product_comparisons,
    purchase_reasons,
    recruitment,
    shipment_forecast,
    tool_library,
    training_budget,
    when_to_meet,
)
from edsl.runner import Runner
from edsl.sharedstate.dsl_runtime import default_runtime


class Poll:
    """Reopen the package and retain only the state committed by the survey runner."""

    def __init__(self, path, builder, **kwargs):
        survey, config = builder(state_id=str(uuid4()), **kwargs)
        schema = config if isinstance(config, dict) else {}
        survey.save(path, sync_coop=False)
        self.survey = Survey.load(path)
        validate_humanize_schema(self.survey, schema)
        assert self.survey.to_dict() == survey.to_dict()
        steps = self.survey._state_writes
        step = next(iter(steps.values()))[0]
        assert step.scope == "study"
        self.target = step.target
        self.machine = step.definition.machines[self.target]
        self.state = default_runtime().initial_state(self.machine)
        self.questions = {}

    def respond(self, identity, **answers):
        observed = {}
        prior = {}

        def answer(self, question, scenario):
            # Direct agents receive piped options and the read snapshot separately.
            rendered = question.render({**scenario, **prior})
            observed[question.question_name] = rendered
            choice = answers[question.question_name]
            value = choice(rendered) if callable(choice) else choice
            prior[question.question_name] = {"answer": value}
            return value

        self.questions = observed
        agent = Agent(name=identity, traits={"respondent_id": identity})
        agent.add_direct_question_answering_method(answer)
        results = (
            Runner()
            .submit(self.survey.by(agent).by(Model("test")), cache=False)
            .results()
        )
        assert not results.has_unfixed_exceptions
        for binding in results.shared_state["bindings"]:
            for event in binding["events"]:
                if event["kind"] == "write":
                    self.state = event["state"][self.target]
        return results[0].answer

    def table(self, key="status"):
        return default_runtime().render_view(self.machine, self.state)[key]


@pytest.fixture
def poll(tmp_path):
    def create(builder, **kwargs):
        return Poll(tmp_path / "study.ep", builder, **kwargs)

    return create


def test_recruitment_stops_overflow_but_admits_the_final_place(poll):
    study = poll(recruitment.build_survey)
    for i in range(5):
        assert (
            study.respond(f"w{i}", gender="Woman", experience="Later hours")[
                "admission"
            ]
            == "admitted"
        )
    for answer in ("Woman", "Prefer not to answer"):
        assert study.respond(answer, gender=answer)["admission"] == "screened_out"
        assert "experience" not in study.questions
    for i in range(5):
        assert (
            study.respond(f"m{i}", gender="Man", experience="More locations")[
                "admission"
            ]
            == "admitted"
        )
    assert study.respond("late")["enrollment"] == "closed"
    assert [row["filled"] for row in study.table()["rows"]] == [5, 5]


def test_exhibit_label_and_comprehension_follow_the_assigned_arm(poll):
    study = poll(museum.build_survey)
    for person, arm, choice in [
        ("a", "Technical", museum.ANSWERS[0]),
        ("b", "Story", museum.ANSWERS[1]),
    ]:
        study.respond(person, print_quiz=choice)
        assert museum.LABELS[arm] in study.questions["print_quiz"].question_text
    assert [(r["starts"], r["answers"], r["rate"]) for r in study.table()["rows"]] == [
        (1, 1, 100),
        (1, 1, 0),
    ]


def test_product_pairs_display_exact_assignments_and_stop_at_budget(poll):
    study = poll(product_comparisons.build_survey, budget=2)
    for person in ("a", "b"):
        study.respond(person, preference=lambda q: q.question_options[0])
        assert (
            study.questions["preference"].question_options
            == study.state["assignments"][person]["options"]
        )
    assert study.respond("late")["pairwise_gate"] == "closed"
    assert study.table()["metrics"] == {"Comparisons": 2, "Target": 2}
    scores = [row["score"] for row in study.table()["rows"]]
    assert scores == sorted(scores, reverse=True) and scores[0] > 0


def test_customer_vocabulary_grows_then_collection_stops(poll):
    study = poll(purchase_reasons.build_survey, patience=2)
    study.respond("a", reason="Other", other_reason="Local service")
    for person in ("b", "c"):
        study.respond(person, reason="Local service")
        assert "Local service" in study.questions["reason"].question_options
        assert "other_reason" not in study.questions
    assert study.respond("late")["discovery_gate"] == "closed"
    assert {"reason": "Local service", "customers": 3} in study.table()["rows"]


def test_shipment_forecasts_pool_opposite_outcomes(poll):
    study = poll(shipment_forecast.build_survey)
    keys = study.survey["forecast"].answer_keys
    for who, endpoint in [("planner", keys[0]), ("dispatcher", keys[-1])]:
        study.respond(who, forecast={k: float(k == endpoint) for k in keys})
    table = study.table()
    assert table["metrics"] == {"Forecasts": 2}
    assert [r["mean"] for r in table["rows"]] == [0.5] + [0.0] * 8 + [0.5]


def test_priority_ballots_keep_first_place_as_rank_one(poll):
    study = poll(average_ranks.build_survey)
    labels = average_ranks.OPTIONS
    study.respond("a", priorities=labels)
    assert [r["average"] for r in study.table("leaderboard")["rows"]] == [1, 2, 3, 4]
    study.respond("b", priorities=list(reversed(labels)))
    assert study.table("leaderboard")["rows"] == [
        {"option": s, "average": 2.5} for s in sorted(labels)
    ]


def test_equipment_releases_return_to_the_next_borrower(poll):
    study = poll(tool_library.build_survey)
    tool = tool_library.TOOLS[0]
    study.respond("first", tool=tool, decision="Release")
    study.respond("second", tool=tool, decision="Confirm")
    study.respond("third", tool=tool_library.TOOLS[1], decision="Confirm")
    assert tool not in study.questions["tool"].question_options
    assert study.table()["metrics"]["Available tools"] == 1


def test_meeting_ballots_show_prior_availability_and_update_live_rows(poll):
    study = poll(
        when_to_meet.build_grid_poll,
        days=["Tue", "Wed"],
        times=["AM"],
        publish_respondents=True,
        live_results_slug="test-meeting",
    )
    study.respond(
        "a", display_name="Ali", availability={"Tue AM": "OK", "Wed AM": "No"}
    )
    study.respond(
        "b", display_name="Bo", availability={"Tue AM": "Possible", "Wed AM": "OK"}
    )
    assert "Ali" in study.questions["availability"].question_text
    assert study.table()["rows"] == [
        {"name": "Ali", "slot_0": "OK", "slot_1": "No"},
        {"name": "Bo", "slot_0": "Possible", "slot_1": "OK"},
    ]


def test_training_allocates_affordable_requests_and_tracks_unmet_demand(poll):
    study = poll(training_budget.build_survey, budget=550)
    for person, course in [
        ("a", "Project planning"),
        ("b", "Data visualization"),
        ("c", "Spreadsheet modeling"),
    ]:
        study.respond(person, course=course)
    assert study.table()["metrics"] == {
        "Budget ($)": 550,
        "Committed ($)": 550,
        "Remaining ($)": 0,
    }
    assert [row["waiting"] for row in study.table()["rows"]] == [0, 0, 1]
    study.respond("b", course="Data visualization")
    assert study.table()["rows"][-1]["waiting"] == 1


def test_invoice_review_requires_distinct_checks_and_routes_discrepancies(poll):
    study = poll(invoice_review.build_survey)
    study.respond("auditor1", invoice="INV-101", decision="Matches records")
    study.respond("auditor1", invoice="INV-102", decision="Flag discrepancy")
    assert "INV-101" not in study.questions["invoice"].question_options
    assert "6 cases" in study.questions["decision"].question_text
    study.respond("auditor2", invoice="INV-101", decision="Matches records")
    study.respond("auditor3", invoice="INV-103", decision="Flag discrepancy")
    assert study.respond("late")["queue"] == "empty"
    assert [(r["status"], r["reviews"]) for r in study.table()["rows"]] == [
        ("Cross-checked", 2),
        ("Investigate", 1),
        ("Investigate", 1),
    ]


def test_competing_training_requests_use_the_committed_balance():
    _, states = training_budget.build_survey(budget=350)
    machine = states.definition.machines["board"]
    runtime = default_runtime()
    state = runtime.initial_state(machine)
    for who in ("a", "b", "a"):
        state = runtime.execute(
            machine, state, "request", {"person": who, "course": "Project planning"}
        ).state
    assert state["requests"]["a"]["funded"] and not state["requests"]["b"]["funded"]
    conflict = runtime.execute(
        machine, state, "request", {"person": "a", "course": "Data visualization"}
    )
    assert conflict.event["reason_code"] == "request_changed"
    assert conflict.state == state


def test_closed_invoice_ignores_late_checks_and_preserves_original_decisions():
    _, states = invoice_review.build_survey()
    machine = states.definition.machines["board"]
    runtime = default_runtime()
    state = runtime.initial_state(machine)

    def vote(who, decision):
        return runtime.execute(
            machine,
            state,
            "review",
            {"invoice": "INV-101", "reviewer": who, "decision": decision},
        )

    state = vote("a", "Matches records").state
    assert vote("a", "Matches records").state == state
    assert vote("a", "Flag discrepancy").event["reason_code"] == "review_changed"
    state = vote("b", "Flag discrepancy").state
    late = vote("c", "Matches records")
    assert late.event["reason_code"] == "case_closed" and late.state == state
