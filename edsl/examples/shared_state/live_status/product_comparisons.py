"""Allocate bounded pairwise comparisons among proposed shipping services."""

from dataclasses import replace

from edsl.examples.shared_state.machine_primitives.pairwise_comparisons import (
    build_machine,
)
from edsl.examples.shared_state.pairwise_comparisons import questionnaire
from edsl.sharedstate import (
    constant,
    dashboard_table,
    field,
    local,
    map_sequence,
    record,
    reduce,
)

from edsl.sharedstate import SharedState, SharedStateMap

SERVICES = (
    "Pickup lockers",
    "Two-hour delivery window",
    "Weekend delivery",
    "Live parcel tracking",
)


def build_survey(*, items=SERVICES, budget=24, state_id="shipping-services"):
    base = build_machine(items=items, budget=budget)
    item = local("item")
    scores = map_sequence(
        constant("items"),
        item="item",
        value_expr=record(
            service=item,
            score=field("ratings").get(item),
        ),
    )
    status = dashboard_table(
        "Shipping service preferences",
        columns={"service": "Service", "score": "Preference score"},
        rows=reduce(
            "sort_records",
            scores,
            fields=["score", "service"],
            descending=[True, False],
        ),
        metrics={"Comparisons": field("comparisons"), "Target": constant("budget")},
    )
    machine = replace(base, view={**base.view, "status": status})
    states = SharedStateMap(SharedState(comparisons=machine), state_id=state_id)
    board = states.by("study").comparisons
    return questionnaire(board), states
