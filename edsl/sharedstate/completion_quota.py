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


def quota_answer_template(target: str, *, record: bool = False) -> str:
    """Consume the quota snapshot in its own compute step, failing closed."""
    if not isinstance(target, str) or not target.isidentifier():
        raise ValueError("A quota target must be an identifier")
    view = "shared_state." + target
    value = (
        "'counted' if " + view + ".counted else 'error'"
        if record else "'met' if " + view + ".met else 'open'"
    )
    return "{{ (" + value + ") if " + view + " is defined else 'error' }}"


def quota_pool_template(targets):
    """Return open arm indices as JSON, or an empty pool on a missing read.

    Attach one completion counter read per arm in the same order. Pass the
    resulting question's answer to a balanced allocator with eligibility.
    """
    if (
        not isinstance(targets, (list, tuple)) or len(targets) < 2
        or not all(isinstance(t, str) and t.isidentifier() for t in targets)
        or len(set(targets)) != len(targets)
    ):
        raise ValueError("Provide at least two distinct quota targets in arm order")
    # Bracket access also works when a machine name is a dict method.
    refs = [f"shared_state[{name!r}]" for name in targets]
    valid = " and ".join(f"{ref} is defined and {ref}.met is boolean" for ref in refs)
    arms = " + ".join(f"([] if {ref}.met else ['{i}'])" for i, ref in enumerate(refs))
    return "{{ ((" + arms + ") if shared_state is defined and " + valid + " else []) | tojson }}"
