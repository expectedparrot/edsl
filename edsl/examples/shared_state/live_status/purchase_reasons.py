"""Recruit customers until a run of answers adds no new purchase reason."""

from dataclasses import replace

from edsl.examples.shared_state.machine_primitives.reason_discovery import (
    DEFAULT_SEEDS,
    build_machine,
)
from edsl.examples.shared_state.reason_discovery import questionnaire
from edsl.sharedstate import dashboard_table, field, local, map_sequence, record, reduce
from . import study_board


def build_survey(
    *, seed_reasons=DEFAULT_SEEDS, patience=10, state_id="purchase-reasons"
):
    base = build_machine(seed_reasons, patience)
    reason = local("reason")
    counts = reduce("count_by", field("responses").values())
    status = dashboard_table(
        "Customer reasons for purchase",
        columns={"reason": "Reason", "customers": "Customers"},
        rows=map_sequence(
            field("reasons"),
            item="reason",
            value_expr=record(
                reason=reason,
                customers=counts.get(reason.casefolded(), 0),
            ),
        ),
        metrics={
            "Customers": field("responses").length(),
            "Consecutive familiar reasons": field("quiet_streak"),
        },
    )
    states, board = study_board(
        replace(base, view={**base.view, "status": status}), state_id
    )
    survey = questionnaire(board)
    survey["other_reason"].question_text = (
        "What other reason led you to choose this product? Your wording becomes an option for "
        "later customers and can appear on the live results page. Leave out names and account details."
    )
    return survey, states
