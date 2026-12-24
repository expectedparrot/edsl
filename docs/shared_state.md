# Shared state in EDSL

Shared state lets several interviews read and update the same serializable state
machine. The authoring objects describe behavior and routing; execution storage is
chosen by EDSL.

This implementation overview accompanies the canonical
[shared-state manual](https://docs.expectedparrot.com/en/latest/shared_state), maintained in Mintlify.
Use that manual for the complete tutorial and current reference.

For simulations without interviews, [The Expected Parrot approach to
simulation](ep_simulation.md) builds a city from individual decision makers,
tests the rules and runs the same experiment in Python and Rust.

## The four authoring objects

`Machine` defines one state machine. It contains constants, typed fields, commands,
and a public view.

```python
from edsl.sharedstate import (
    Command, Machine, StateType, field, arg, put, reduce, state_field,
)

activities = ("bike ride", "sailing", "hike", "beach day")

activity_poll = Machine(
    name="ActivityPoll",
    constants={"activities": activities},
    fields={
        "votes": state_field(StateType.map(StateType.text(), StateType.choice(activities)), {}),
    },
    commands={
        "vote": Command(
            inputs={"voter": StateType.text(), "activity": StateType.choice(activities)},
            effects=(put("votes", arg("voter"), arg("activity")),),
        ),
    },
    view={
        "votes": field("votes"),
        "counts": reduce("count_by", field("votes").values()),
    },
)
```

`SharedState` names the machines that compose one state definition:

```python
from edsl.sharedstate import SharedState

definition = SharedState(poll=activity_poll)
```

`SharedStateMap` identifies a durable collection of independently scoped instances
of that definition:

```python
from edsl.sharedstate import SharedStateMap

polls = SharedStateMap(definition, state_id="weekend-activity-study")
```

The map does not contain a filename or server connection. An explicit `state_id`
means that later local runs using the same definition and identifier continue from
the same state. Omitting it creates a fresh identifier.

`ScopedState` is obtained with `.by(...)`. A scope may be any serializable value,
including a value resolved from the current interview:

```python
from edsl.sharedstate import current

family_poll = polls.by(current.agent.family_id)
```

The map is the container of scopes. `family_poll` is a declarative reference to one
entry; it does not read storage while the survey is being built.

## Reads and writes are Survey steps

An explicit read immediately before a question refreshes the state visible to that
question. A command immediately after a question becomes a write using its answer.

```python
from edsl import QuestionMultipleChoice, Survey

activity = QuestionMultipleChoice(
    question_name="activity",
    question_text=(
        "Current votes: {{ shared_state.poll.votes }}. "
        "Which activity should the group choose?"
    ),
    question_options=list(activities),
)

survey = Survey([
    family_poll.poll.read(),
    activity,
    family_poll.poll.vote(
        voter=current.agent.name,
        activity=activity.answer,
    ),
])
```

`current.agent.name` and `activity.answer` are serializable references. They are
resolved only when that interview reaches the step. The Jinja expression is only
presentation: the explicit read determines which state is supplied to the prompt.

Survey creation rejects unknown commands, missing or extra inputs, writes before a
question, unavailable answer references, conflicting definitions for one
`state_id`, and duplicate step identifiers.

## Scheduling determines visibility

A live serial schedule lets each participant observe preceding commits:

```python
from edsl import InterviewSchedule

schedule = InterviewSchedule.grouped_round_robin(
    group_by="family_id",
    order_by="turn",
)
```

A snapshot round gives every participant in the same group the state committed at
the beginning of that round, even if another participant finishes early:

```python
schedule = InterviewSchedule.rounds(
    count=3,
    group_by="family_id",
    within_round="concurrent",
    state_visibility="snapshot",
)
```

Concurrency limits control resource use; they do not create visibility barriers.
The interview schedule expresses those barriers.

## Completion is typed

A machine may define `complete_when`. Its scoped handle then provides a typed
condition to the schedule:

```python
game = games.by(current.agent.pair_id).game

schedule = InterviewSchedule.grouped_round_robin(
    "pair_id",
    "turn",
    stop_when=game.is_complete(),
)
```

This replaces string pairs naming a primitive and predicate. Supplying
`.is_complete()` for a machine without `complete_when` fails while authoring.
`finalize_when=game.is_complete()` applies the machine's close effects once.

A machine that has close effects but no automatic completion predicate can also
be closed explicitly as a Survey step:

```python
survey = Survey([
    auction.read(),
    bid,
    auction.bid(amount=bid.answer),
    auction.close(),
])
```

`.close()` is a serializable, idempotent state transition. It is most useful when
the survey structure itself identifies the final writer. For multi-participant
mechanisms, prefer a `complete_when` predicate with `finalize_when`, so settlement
occurs exactly when the shared state becomes complete.

## Local execution

EDSL binds state definitions to `SQLiteStateBackend`. SQLite transactions serialize
read-modify-write operations across threads and separate Python worker processes.
The backend is execution infrastructure and is not included in the Survey.

The backend contract is:

```python
class StateBackend(Protocol):
    def read(self, operation, *, at_sequence=None) -> ObservedState: ...
    def apply(self, operation) -> AdvisoryWriteOutcome: ...
    def finalize(self, condition, scope, *, execution_id): ...
    def snapshot(self, scope, *, at_sequence=None) -> StateSnapshot: ...
    def history(self, *, after_sequence=0) -> list[dict]: ...
    def checkpoint(self) -> int: ...
```

Writes are atomic and idempotent under retry. Every valid command write is processed;
a false `require` condition produces an unchanged successful write rather than a
rejection. A returned write outcome is always advisory: callers must not interpret it
as a durable receipt or use it to coordinate later work. Coordination comes from
subsequent reads and the schedule. Invalid definitions, unresolved references, and
type violations are programming errors and roll back before an event is committed.
An operation ID is stable across answer changes: reusing it with different inputs
or runtime context raises an error instead of becoming a second write.

The SQLite backend pins each state ID to its definition and runtime version.
Changed definitions require a new state ID or an explicitly audited migration.
Legacy stores without a definition record require verified, explicit adoption
using `adopt_legacy_definition=True`; this cannot prove their original definition.
See [Workflow and shared-state execution contracts](https://docs.expectedparrot.com/en/latest/coordinated-research/execution-contracts)
for recovery across separate workflow/state databases and rollout guidance.

## PostgreSQL application transactions

`PostgresStateBackend(state_map, engine, namespace=...)` commits each operation
independently. To commit state effects together with an application record, pass
a SQLAlchemy `Connection` with an active transaction instead:

```python
with engine.begin() as connection:
    backend = PostgresStateBackend(state_map, connection, namespace=namespace)
    backend.apply(resolved_write)
    connection.execute(answers.insert().values(response_id=response_id, answer=answer))
```

The caller owns commit and rollback. Each state operation uses a savepoint so
a caught failure cannot leave partial events behind. Reads, checkpoints, and
finalization participate in the same transaction. Bind a new backend after the
transaction ends or when entering a different caller-owned savepoint.

With an `AsyncSession`, construct and use the backend inside `session.run_sync`,
passing `sync_session.connection()`. Do not retain the synchronous backend for
use outside that callback. Locks remain held until the caller's transaction ends;
keep provider calls and other slow external work outside that transaction.

This is a prerequisite for native Humanize support, not an integration with its
navigation or submission routes. Those routes still need stable presentation/read
identities and must apply state effects only after validating an accepted answer.

## Results provenance

`Results.shared_state` contains one binding record per `state_id` touched by the
run. Each binding contains:

- the complete machine definition;
- an entry snapshot for every scope touched by this run;
- every read and write event produced by this run; and
- an exit snapshot for every touched scope.

Each read has a unique `read_id`, the observed version, and the exact public value
returned to the interview. Each write records its resolved inputs, committed
version, execution and step identifiers, and materialized state.

When another local run uses the same explicit `state_id`, its entry snapshot begins
at the previous run's exit state. Its `Results` still contains only its own events.

## Definition validation

Creating `SharedState(...)` validates every machine recursively. Validation covers:

- field and nested container initial values;
- known expression operations and reference namespaces;
- effect/reducer/type names and expression argument counts;
- declared fields, constants, and command inputs;
- command targets and declared algorithms;
- public views against the initial state; and
- complete JSON serialization.

Persisted inputs, states, and public views require finite numbers and string map
keys, including under `StateType.any()`. Encode numeric grouping keys explicitly in JSON
views. Symbolic expressions reject Python truth-value coercion; use DSL `&`, `|`,
`~`, and `choose()` instead of Python `and`, `or`, `not`, and `if`.

The DSL does not execute Python source, import modules, access files, or perform
network operations. More complicated algorithms must be registered under explicit,
versioned capability names.

## Complete examples

- `edsl/examples/shared_state/shared_state_activity_poll.py` demonstrates scoped live voting.
- `edsl/examples/shared_state/shared_state_activity_poll_repeated.py` demonstrates repeated paths.
- `edsl/examples/shared_state/economic_game_ultimatum.py` demonstrates typed completion and
  finalization.
- `tests/fixtures/shared_state/dsl/` contains one machine definition per state pattern.
- `docs/shared_state_execution_matrix.md` records executable coverage of every
  retained machine.
