# Machines and scopes

## Machine contract

A `Machine` is a versioned, data-only transition system. It contains:

- `constants`: immutable configuration referenced with `constant(name)`;
- `fields`: typed persistent values and initial expressions;
- `commands`: typed inputs, optional requirements, and atomic effects;
- `view`: derived values exposed to readers without adding stored fields;
- optional `complete_when`, `close_effects`, and versioned algorithm dependencies.

Build expressions with the EDSL shared-state DSL (`field`, `arg`, `local`,
`choose`, comparisons, collection operations) and effects such as `assign`,
`put`, `append`, `require`, `reject`, and `when`. Keep transitions declarative
and JSON-serializable. Python authoring helpers may construct these objects, but
runtime behavior must be represented in the serialized definition.

Initial expressions may refer to other fields. The runtime initializes these in
dependency order, independent of JSON key order; forward references are allowed
and cycles are rejected. A dotted field reference depends on its root field.
This matters when reopening canonically sorted workflow definitions.

Validate with `machine.validate()`. `Machine.to_json()` emits the versioned
definition and `Machine.from_json()` reads it. `Runtime.initial_state`,
`Runtime.execute`, `Runtime.render_view`, and `Runtime.complete` are useful for
local deterministic simulation. Each command evaluates its effects against one
pre-command snapshot and commits the transition atomically; a rejected command
leaves the state unchanged.

`put(..., once=True)` gives first-write-wins behavior for a key. Use it only when
retries or later writes must not replace the first accepted value. Requirements
and type declarations should encode the mechanism's actual invariants rather
than relying on survey wording.

## State spaces and scope identity

Name one machine in a `SharedState`, then use a `SharedStateMap` to assign
independent spaces to stable scope keys. A map holds exactly one machine; use a
separate map for each machine. Machines never read or change each other's
state, so tightly coupled values belong in one machine as separate fields.

```python
from edsl.sharedstate import SharedState, SharedStateMap

state_map = SharedStateMap(SharedState(poll=activity_poll), state_id="study-poll-v1")
group = state_map.by("group-17")
```

Choose a scope that matches the sharing boundary: respondent, group, session,
or another stable unit. The `state_id` identifies the definition/backend across
resumption; scope keys partition data inside that map. A new map normally means
a new state identity. Preserve the serialized map and definition to resume the
same state, and use a new identity for an independent run.

Machines with custom algorithms require the matching runtime capability. Check
`machine.required_capabilities()` and use a runtime that registers the declared
algorithm versions. Do not assume a generic installation can execute an
extension just because it can deserialize the machine.

## Versioning a state space

A `SharedStateMap` is an EDSL object with a git-backed `.ep` package. The
package keeps `state.json` (state ID, description, machine name) apart from a
pretty-printed `machine.json`, so a diff between versions shows exactly which
fields, commands or views changed:

```python
board = SharedStateMap(SharedState(board=machine), state_id="blockfall-board",
                       description="Global high-score board")
first = board.git.save("blockfall-board.ep", message="initial board")
board.git.tag("launch")
launched = SharedStateMap.git.load("blockfall-board.ep", ref="launch")
print(board.git.diff(first["commit"], "HEAD"))
```

`ep inspect blockfall-board.ep` summarizes the machine and `ep log
blockfall-board.ep` lists its commits. `ep state create` makes a package from
Machine JSON, and `ep state diff blockfall-board.ep --from launch` summarizes
what changed (see `cli.md`). Shared-state packages can't be pushed to
Expected Parrot yet; keep them local. Surveys built from a loaded package attach
state exactly as before: steps carry the `state_id` and the definition.

## Survey attachment checks

Use a machine's `checks` list to declare a finite command domain and required
properties, for example `{"cases": cases, "invariant": "capacity_ok"}`.
Survey construction and reload verify the attached target. Catch
`edsl.sharedstate.StateCheckError` for the status and replay trace, or
`SharedStateAuthoringError` for invalid bindings. Scheduled stop or finalization
also checks completion paths using the combined set of declared calls.
