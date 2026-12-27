"""Compile derived columns as one read-only view over a recorded row."""

from ..dsl import Expr, Machine, StateType, choose, current, state_field, walk


RESERVED = frozenset(
    {
        "run_id",
        "round",
        "replicate",
        "seed",
        "rejections",
        "stop_reason",
        "member_index",
    }
)


def observer(record, expressions, machines=()):
    # This machine joins the Rust view dispatcher only. It has no trial
    # instance, scheduled transitions, random stream or private fields.
    name = "Measurements"
    while name in machines:
        name += "X"
    fields = {k: state_field(StateType.any(), 0) for k in record}
    # Machine validation renders an initial view before any record exists.
    # Defer evaluation until the first real row, including round zero.
    recording = current("round", -1) >= 0
    view = {k: choose(recording, x, None) for k, x in expressions.items()}
    return Machine(name, {}, fields, {}, view)


def validate(record, expressions):
    if not record:
        raise ValueError("Measurements require an explicit record")
    if not isinstance(expressions, dict) or not all(
        isinstance(k, str) and k.isidentifier() for k in expressions
    ):
        raise ValueError("Expected measurement names to be identifiers")
    if collisions := expressions.keys() & RESERVED:
        raise ValueError(f"Reserved result columns: {sorted(collisions)}")
    if collisions := expressions.keys() & record:
        raise ValueError(
            f"Measurements overwrite recorded columns: {sorted(collisions)}"
        )
    if not all(isinstance(x, Expr) for x in expressions.values()):
        raise ValueError("Measurements must be state machine expressions")
    machine = observer(record, expressions)
    machine.validate()
    for x in walk(expressions):
        if isinstance(x, Expr) and x.op == "ref":
            ns, key = x.kwargs["namespace"], x.kwargs["name"]
            if ns == "local" or (ns == "state" and key in record):
                continue
            if ns != "current" or key not in ("round", "seed"):
                raise ValueError(
                    "Measurements can only read recorded fields, round and seed"
                )
    return machine
