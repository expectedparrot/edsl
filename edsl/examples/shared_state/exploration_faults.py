"""Paired flawed and repaired research mechanisms for the bounded explorer."""

from edsl.sharedstate import (
    Command,
    Machine,
    StateType,
    arg,
    assign,
    choose,
    constant,
    current_value,
    field,
    put,
    require,
    state_field,
)


def single_seat(*, repaired):
    """Two different respondents can both claim the last seat."""
    claims = field("claims")
    machine = Machine(
        "SingleSeat",
        {},
        {
            "claims": state_field(
                StateType.map(StateType.text(), StateType.boolean()), {}
            )
        },
        {
            "claim": Command(
                {"who": StateType.choice(["A", "B"])},
                (put("claims", arg("who"), True, once=True),),
                require=(
                    claims.length() == 0 if repaired else ~claims.contains(arg("who"))
                ),
            )
        },
        view={"within_capacity": claims.length() <= 1},
        complete_when=claims.length() >= 1,
    )
    cases = [{"command": "claim", "inputs": {"who": who}} for who in ("A", "B")]
    return machine, cases, {"invariant": "within_capacity"}


def payout(*, repaired):
    """Settlement zeroes escrow and must also credit the original balance."""
    escrow, paid = field("escrow"), field("paid")
    machine = Machine(
        "Payout",
        {},
        {
            "escrow": state_field(StateType.integer(), 10),
            "paid": state_field(StateType.integer(), 0),
        },
        {
            "settle": Command(
                {},
                (
                    assign("escrow", 0),
                    assign("paid", paid + escrow if repaired else paid),
                ),
                require=escrow > 0,
            )
        },
        view={"conserved": escrow + paid == 10},
        complete_when=escrow == 0,
    )
    return machine, [{"command": "settle"}], {"invariant": "conserved"}


def quorum(*, repaired):
    """A panel of two can never supply a third distinct vote."""
    votes = field("votes")
    people = ["A", "B"]
    machine = Machine(
        "Quorum",
        {},
        {
            "votes": state_field(
                StateType.map(StateType.text(), StateType.boolean()), {}
            )
        },
        {
            "vote": Command(
                {"who": StateType.choice(people)},
                (put("votes", arg("who"), True, once=True),),
            )
        },
        view={},
        complete_when=votes.length() >= (len(people) if repaired else len(people) + 1),
    )
    return machine, [{"command": "vote", "inputs": {"who": who}} for who in people], {}


def review(*, repaired):
    """Clean submissions finish, but a returned submission can circulate forever."""
    phase = field("phase")
    phases = ["submitted", "returned", "revised", "approved"]
    machine = Machine(
        "Review",
        {},
        {"phase": state_field(StateType.choice(phases), "submitted")},
        {
            "approve": Command(
                {}, (assign("phase", "approved"),), require=phase == "submitted"
            ),
            "return": Command(
                {}, (assign("phase", "returned"),), require=phase == "submitted"
            ),
            "revise": Command(
                {}, (assign("phase", "revised"),), require=phase == "returned"
            ),
            "resubmit": Command(
                {},
                (assign("phase", "submitted" if repaired else "returned"),),
                require=phase == "revised",
            ),
        },
        view={},
        complete_when=phase == "approved",
    )
    return (
        machine,
        [{"command": name} for name in machine.commands],
        {"check_completion": True},
    )


def reviewer_dashboard(*, repaired):
    """After the last allocation, only a reviewer's dashboard divides by zero."""
    remaining = field("remaining")
    average = constant("credits") / remaining
    if repaired:
        average = choose(remaining == 0, 0, average)
    machine = Machine(
        "ReviewerDashboard",
        {"credits": 10},
        {"remaining": state_field(StateType.integer(), 1)},
        {
            "allocate": Command({}, (assign("remaining", 0),)),
            "refresh": Command({}, ()),
        },
        view={
            "credits_per_slot": choose(
                current_value("role", "") == "reviewer", average, None
            )
        },
        complete_when=remaining == 0,
    )
    return (
        machine,
        [
            {"command": "allocate"},
            {"command": "refresh", "current": {"role": "reviewer"}},
        ],
        {},
    )


def embargo(*, repaired):
    """Closing publishes an embargoed result even if no stored field changes."""
    reviewed = field("reviewed")
    machine = Machine(
        name="Embargo",
        constants={},
        fields={"reviewed": state_field(StateType.boolean(), False)},
        commands={"approve": Command({}, (assign("reviewed", True),))},
        close_effects=(require(reviewed, code="review_pending"),) if repaired else (),
        view={"publication_allowed": ~current_value("closed", False) | reviewed},
        complete_when=reviewed,
    )
    return (
        machine,
        [{"command": "approve"}, {"operation": "close"}],
        {"invariant": "publication_allowed"},
    )


def award_queue(*, repaired):
    """Two independent close requests can consume both the winner and the alternate."""
    queue = field("queue")
    guard = (
        (require(queue.length() == 2, code="award_already_settled"),)
        if repaired
        else ()
    )
    machine = Machine(
        name="AwardQueue",
        constants={},
        fields={
            "queue": state_field(
                StateType.sequence(StateType.text()), ["winner", "alternate"]
            )
        },
        commands={},
        close_effects=(*guard, assign("queue", queue.drop_first())),
        view={"alternate_retained": queue.contains("alternate")},
        complete_when=queue.length() < 2,
    )
    return machine, [{"operation": "close"}], {"invariant": "alternate_retained"}


def empty_settlement(*, repaired):
    """Closing an empty bonus pool attempts to divide its credits by zero."""
    claims = field("claims")
    guard = (require(claims > 0, code="no_claims"),) if repaired else ()
    machine = Machine(
        name="EmptySettlement",
        constants={"credits": 10},
        fields={
            "claims": state_field(StateType.integer(), 0),
            "settled": state_field(StateType.boolean(), False),
            "per_claim": state_field(StateType.number(), 0),
        },
        commands={"claim": Command({}, (assign("claims", 1),))},
        # Placing the guard after the first assignment also exercises rollback.
        close_effects=(
            assign("settled", True),
            *guard,
            assign("per_claim", constant("credits") / claims),
        ),
        view={"published": current_value("closed", False)},
        complete_when=field("settled"),
    )
    return machine, [{"command": "claim"}, {"operation": "close"}], {}


SCENARIOS = (
    single_seat,
    payout,
    quorum,
    review,
    reviewer_dashboard,
    embargo,
    award_queue,
    empty_settlement,
)


def main():
    """Print coverage and a shortest witness for each flawed and repaired pair."""
    import json

    from edsl.sharedstate.exploration import explore_machine

    results = []
    for scenario in SCENARIOS:
        for repaired in (False, True):
            machine, cases, checks = scenario(repaired=repaired)
            report = explore_machine(machine, cases, **checks)
            results.append(
                {
                    "machine": machine.name,
                    "variant": "repaired" if repaired else "flawed",
                    "coverage": report["coverage"],
                    "completion_check": report["completion_check"],
                    "states": len(report["states"]),
                    "attempted": report["attempted"],
                    "first_finding": next(iter(report["findings"]), None),
                }
            )
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
