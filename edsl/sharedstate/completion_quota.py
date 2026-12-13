"""Shared counters for surveys that check availability before the final submission."""

from .dsl import (
    Command,
    Machine,
    StateType,
    arg,
    constant,
    current,
    field,
    put,
    require,
    state_field,
)


def completion_quota(limit: int) -> Machine:
    """Count each qualifying respondent once, even across retries.

    Read `met` at each routing decision. Attach `record` only to a terminal
    compute question on qualifying paths. Reads never reserve capacity.
    Two people already past a check may both finish, so the count can exceed
    the threshold. Use independent machines for different segments.
    """
    if type(limit) is not int or limit < 0:
        raise ValueError("limit must be a nonnegative integer")
    rid = arg("respondent_id")
    completed = field("completed")
    machine = Machine(
        name="CompletionQuota",
        constants={"limit": limit},
        fields={
            "completed": state_field(
                StateType.map(StateType.text(), StateType.boolean()), {}
            )
        },
        commands={
            "record": Command(
                inputs={"respondent_id": StateType.text()},
                timing="before_question",
                effects=(
                    require(rid.stripped().length() > 0, code="missing_respondent_id"),
                    put("completed", rid, True, once=True),
                ),
            )
        },
        view={
            "met": completed.length() >= constant("limit"),
            "counted": completed.contains(current("respondent_id", "")),
        },
    )
    machine.validate()
    return machine
