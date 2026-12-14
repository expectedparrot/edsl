"""Reusable, atomic one-of-N allocation with persistent respondent assignments."""

import secrets

from .dsl import (
    Command,
    Machine,
    StateType,
    arg,
    assign,
    choose,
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


def allocation_answer_template(machine_name, sample_size):
    """Consume just this reservation, keeping IDs such as 1 and 10 distinct."""
    view = "shared_state." + machine_name + ".alternative"
    if sample_size == 1:
        return "{{ " + view + " }}"
    return (
        "{{ ('|' ~ "
        + view
        + " | join('|') ~ '|') if shared_state is defined and "
        + view
        + " | default([], true) | length == "
        + str(sample_size)
        + " else '' }}"
    )


def balanced_allocator(
    alternatives,
    *,
    seed=None,
    sample_size=1,
    with_eligibility=False,
    rounds=None,
    uniform_rounds=(),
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

    For one distinct selection per round, pass a list of round IDs. Each
    allocate command supplies a round_id. Counts are separate per round,
    while a respondent's earlier selections are excluded across rounds.
    The private alternatives view maps visited round IDs to selected IDs.
    Rounds can be visited in any order and retries keep their reservation.
    IDs listed in uniform_rounds use a seeded uniform draw from the remaining
    alternatives. Their counts record selections without influencing the draw.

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
    constants = {"alternatives": alternatives, "seed": seed}
    if sample_size > 1:
        # Keep the reservation shape available after a survey round trip.
        constants["sample_size"] = sample_size
    priority = local("n")
    if isinstance(uniform_rounds, (str, bytes)) or (uniform_rounds and rounds is None):
        raise ValueError("uniform_rounds requires a sequence of declared round IDs")
    if rounds is not None:
        if isinstance(rounds, (str, bytes)) or sample_size != 1 or with_eligibility:
            raise ValueError("rounds require single draws with automatic eligibility")
        rounds = list(rounds)
        if (
            not 1 <= len(rounds) <= len(alternatives)
            or any(not isinstance(r, str) or not r.strip() for r in rounds)
            or len(set(rounds)) != len(rounds)
        ):
            raise ValueError("provide distinct round IDs, at most one per alternative")
        inputs["round_id"] = StateType.choice(rounds)
        round_id = arg("round_id")
        uniform_rounds = list(uniform_rounds)
        if any(r not in rounds for r in uniform_rounds):
            raise ValueError("unknown uniform round")
        constants.update(rounds=rounds, uniform_rounds=uniform_rounds)
        priority = choose(constant("uniform_rounds").contains(round_id), 0, priority)
        prior = assignments.get(rid, {})
        first_visit = ~prior.contains(round_id)
        counts = counts.get(round_id)
    # Read each counter once and retain one row per configured alternative.
    rows = map_items(
        counts,
        key="arm",
        value="n",
        key_expr=local("arm"),
        value_expr=record(arm=local("arm"), count=priority),
    ).values()
    if rounds is not None:
        rows = filter_items(
            rows,
            item="row",
            predicate=~prior.values().contains(local("row").get("arm")),
        )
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
                    tied,
                    seed=constant("seed"),
                    scope=round_id if rounds is not None else "allocation",
                    key=rid,
                ).first(),
            ),
        )
        updated = counts.get(selected) + 1
        increment = (
            put("counts", selected, updated)
            if rounds is None
            else put("counts", round_id, counts.with_item(selected, updated))
        )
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
    count_type = StateType.map(StateType.text(), StateType.integer(minimum=0))
    initial_counts = dict.fromkeys(alternatives, 0)
    if rounds is None:
        reserve = put("assignments", rid, selected, once=True)
        if with_eligibility:
            # A repeated command may have an empty pool. Skip selection altogether.
            reserve = when(first_visit, reserve)
        view = {"alternative": assignments.get(current("respondent_id", ""), None)}
    else:
        count_type = StateType.map(StateType.text(), count_type)
        initial_counts = {r: initial_counts.copy() for r in rounds}
        value_type = StateType.map(StateType.text(), value_type)
        reserve = when(
            first_visit, put("assignments", rid, prior.with_item(round_id, selected))
        )
        view = {"alternatives": assignments.get(current("respondent_id", ""), {})}
    machine = Machine(
        name="BalancedAllocator",
        constants=constants,
        fields={
            "counts": state_field(count_type, initial_counts),
            "assignments": state_field(StateType.map(StateType.text(), value_type), {}),
        },
        commands={
            "allocate": Command(
                inputs=inputs,
                timing="before_question",
                effects=(*requirements, when(first_visit, increment), reserve),
            )
        },
        view=view,
    )
    machine.validate()
    return machine
