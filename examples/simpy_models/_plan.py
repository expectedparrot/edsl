"""Wrap one dispatch command in a portable, event-driven simulation."""

from edsl.sharedstate import Call, Machine, Param, Simulation, View


def _plan(
    name,
    calendar,
    effects,
    schedule,
    *,
    fields,
    views,
    max_events,
    until=None,
    constants=None,
    parameters=None,
    inputs=None,
):
    inputs = inputs or {}
    machine = Machine(
        name=name,
        constants={**calendar.constants, **(constants or {})},
        fields={**calendar.fields, **fields},
        commands={
            "dispatch": calendar.command(effects, schedule=schedule, inputs=inputs)
        },
        view={
            **views,
            "last_time": calendar.last_time,
            "finished": calendar.finished(until),
        },
    )
    return Simulation(
        {"system": machine},
        [Call("system", "dispatch", {k: Param(k) for k in inputs})],
        max_rounds=max_events,
        parameters=parameters or {},
        until=View("system", "finished"),
        record={k: View("system", k) for k in (*views, "last_time")},
        history=False,
    )
