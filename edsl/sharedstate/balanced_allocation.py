"""Reusable, atomic one-of-N allocation with persistent respondent assignments."""

import secrets

from .dsl import (
    Command,
    Machine,
    StateType,
    arg,
    assign,
    constant,
    current,
    field,
    expr,
    filter_items,
    let,
    local,
    map_items,
    map_sequence,
    put,
    record,
    reduce,
    require,
    seeded_order,
    state_field,
    take,
    when,
)


def balanced_allocator(
    alternatives, *, seed=None, sample_size=1, with_eligibility=False
):
    """Build a serializable least-assigned allocator, with seeded random ties.

    Counts advance at reservation, before the anchored question. They are not
    exposure or completion counts. Repeated respondent IDs keep their original
    alternative and do not increment counts. Give each study/randomizer its own
    state scope and preserve its backend and state identity when resuming.

    For a subset, the alternative view returns an ordered list of distinct IDs.
    Each selected element receives one count. Presentation order is shuffled
    independently of the count ordering. A single draw retains its scalar view.

    Set with_eligibility=True to supply eligible alternative IDs on each allocate
    command. Counts are shared across eligible pools. A retry keeps the first
    reservation, even if the eligible list has since changed.

    The private read view uses the current ``respondent_id`` context value.
    """
    if isinstance(alternatives, (str, bytes)):
        raise ValueError("alternatives must be a sequence of distinct nonempty strings")
    alternatives = list(alternatives)
    if (
        len(alternatives) < 2
        or any(not isinstance(a, str) or not a.strip() for a in alternatives)
        or len(set(alternatives)) != len(alternatives)
    ):
        raise ValueError("provide at least two distinct nonempty alternatives")
    seed = secrets.token_hex(16) if seed is None else seed
    if not isinstance(seed, str) or not seed.strip():
        raise ValueError("seed must be nonempty text")
    rid = arg("respondent_id")
    counts, assignments = field("counts"), field("assignments")
    if type(sample_size) is not int or not 1 <= sample_size <= len(alternatives):
        raise ValueError(
            "sample_size must be an integer between one and the number of alternatives"
        )
    value_type = StateType.choice(alternatives)
    inputs = {"respondent_id": StateType.text()}
    requirements = [require(rid.stripped().length() > 0, code="missing_respondent_id")]
    first_visit = ~assignments.contains(rid)
    # Read each counter once and retain one row per configured alternative.
    rows = map_items(
        counts,
        key="arm",
        value="n",
        key_expr=local("arm"),
        value_expr=record(arm=local("arm"), count=local("n")),
    ).values()
    if with_eligibility:
        inputs["eligible"] = StateType.sequence(value_type)
        rows = filter_items(
            rows,
            item="row",
            predicate=arg("eligible").contains(local("row").get("arm")),
        )
        requirements.append(
            when(
                first_visit,
                require(
                    rows.length() >= sample_size,
                    code="insufficient_eligible_alternatives",
                ),
            )
        )

    def arms_matching(condition):
        return map_sequence(
            filter_items(local("rows"), item="row", predicate=condition),
            item="row",
            value_expr=local("row").get("arm"),
        )

    n = local("row").get("count")
    ranked = reduce("sort_records", local("rows"), fields=["count", "arm"])
    cutoff = ranked.at(sample_size - 1).get("count")
    tied = arms_matching(n == local("cutoff"))
    if sample_size == 1:
        selected = let(
            "rows",
            rows,
            let(
                "cutoff",
                cutoff,
                seeded_order(
                    tied, seed=constant("seed"), scope="allocation", key=rid
                ).first(),
            ),
        )
        increment = put("counts", selected, counts.get(selected) + 1)
    else:
        lower = arms_matching(n < local("cutoff"))
        # Keep the same seeded tie priority as sorting the full shuffled pool.
        ties = seeded_order(tied, seed=constant("seed"), scope="ties", key=rid)
        remaining = expr("subtract", sample_size, local("lower").length())
        subset = let(
            "rows",
            rows,
            let(
                "cutoff",
                cutoff,
                let("lower", lower, local("lower") + take(ties, remaining)),
            ),
        )
        selected = seeded_order(
            subset, seed=constant("seed"), scope="presentation", key=rid
        )
        value_type = StateType.sequence(value_type)
        increment = assign("counts", reduce("increment_keys", counts, keys=selected))
    reserve = put("assignments", rid, selected, once=True)
    if with_eligibility:
        # A repeated command may have an empty pool. Skip selection altogether.
        reserve = when(first_visit, reserve)
    machine = Machine(
        name="BalancedAllocator",
        constants={"alternatives": alternatives, "seed": seed},
        fields={
            "counts": state_field(
                StateType.map(StateType.text(), StateType.integer(minimum=0)),
                dict.fromkeys(alternatives, 0),
            ),
            "assignments": state_field(StateType.map(StateType.text(), value_type), {}),
        },
        commands={
            "allocate": Command(
                inputs=inputs,
                timing="before_question",
                effects=(*requirements, when(first_visit, increment), reserve),
            )
        },
        view={"alternative": assignments.get(current("respondent_id", ""), None)},
    )
    machine.validate()
    return machine
