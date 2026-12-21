# Shared-state worked examples

## Balanced one-of-N allocation

Use the reusable `balanced_allocator` when only total assignment counts need
balancing. It produces a serializable Machine; it does not balance covariates.

```python
from edsl import QuestionCompute, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, current

states = SharedStateMap(SharedState(allocator=balanced_allocator(["A", "B", "C"])))
allocator = states.by("study-1").allocator
assigned = QuestionCompute(
    question_name="assigned",
    question_text="{{ shared_state.allocator.alternative }}",
    result_type="text",
)
survey = Survey([
    allocator.allocate(respondent_id=current.agent.respondent_id),
    allocator.read(),
    assigned,
])
```

Each agent needs a stable, nonempty text `respondent_id` trait. The before-question
command atomically reserves a least-assigned alternative with seeded random
ties. Retrying the same respondent ID preserves the choice and counts it once.
The private view exposes only that respondent's alternative. The generated seed
is saved in the definition; pass `seed="rehearsal"` for a reproducible fixture.
Counts measure reservations, not confirmed presentation or completion. With
zero initial counts, their range stays at most one under concurrent writes.
Individual choices depend on transaction order. Reuse the saved state identity,
scope, and backend on resume; the Survey package alone does not carry the live
allocation ledger. See `ep results state` for events and snapshots.

## Use a list from state in later questions

A compute question records text by default. With `result_type="json"` it records the
value itself, so later questions can index or loop over a list. Render the value with
`tojson`:

```python
open_slots = QuestionCompute(
    question_name="open_slots",
    question_text="{{ shared_state.calendar.open | tojson }}",
    result_type="json",
)
first_slot = QuestionCompute(
    question_name="first_slot",
    question_text="{{ open_slots.answer[0] }}",
    result_type="text",
)
```

This assumes a machine named `calendar`, read earlier in the survey, whose view has a
list named `open`. If the text isn't valid JSON, the answer is the unrendered
`question_text` and the comment has the error.

## A typed running ledger

This Machine folds a sequence of amounts into a balance and history. The
definition is plain serializable data; transitions run through the shared-state
runtime.

```python
from edsl.sharedstate import (
    Command, Machine, StateType, arg, assign, field, fold, local, record,
    state_field,
)

previous, amount = local("previous"), local("amount")
balance = previous.get("balance") + amount
ledger_type = StateType.record({
    "balance": StateType.number(),
    "history": StateType.sequence(StateType.number()),
})

machine = Machine(
    name="RunningLedger",
    constants={},
    fields={"ledger": state_field(ledger_type, {"balance": 0, "history": []})},
    commands={
        "post": Command(
            inputs={"amounts": StateType.sequence(StateType.number())},
            effects=(assign("ledger", fold(
                arg("amounts"), field("ledger"), item="amount",
                accumulator="previous", accumulator_type=ledger_type,
                body=record(
                    balance=balance,
                    history=previous.get("history").appended(balance),
                ),
            )),),
        )
    },
    view={"ledger": field("ledger")},
)
```

Run the transition locally and inspect the resulting state:

```python
from edsl.sharedstate.dsl_runtime import Runtime

runtime = Runtime()
state = runtime.initial_state(machine)
result = runtime.execute(machine, state, "post", {"amounts": [10, -3, 5]})
print(result.state["ledger"])
# {"balance": 12, "history": [10, 7, 12]}
```

## Attach state to a survey

Read current group state before asking a question, then write the validated
answer through a typed reference. The scope key must be stable for everyone
who shares the same state.

```python
from edsl import QuestionMultipleChoice, Survey
from edsl.sharedstate import (
    Command, Machine, SharedState, SharedStateMap, StateType,
    arg, assign, current, field, state_field,
)

poll_machine = Machine(
    name="ActivityPoll",
    constants={},
    fields={"votes": state_field(StateType.sequence(StateType.text()), [])},
    commands={"vote": Command(
        inputs={"activity": StateType.text()},
        effects=(assign("votes", field("votes").appended(arg("activity"))),),
    )},
    view={"votes": field("votes")},
)

state_map = SharedStateMap(SharedState(poll=poll_machine), state_id="poll-v1")
group = state_map.by(current.agent.group_id)
vote = QuestionMultipleChoice(
    question_name="vote",
    question_text="Choose an activity",
    question_options=["Sailing", "Hiking", "Beach"],
)
survey = Survey([
    group.poll.read(),
    vote,
    group.poll.vote(activity=vote.answer),
])
```

For run ordering, persistence, and provenance inspection, see
[survey execution and state provenance](survey-execution.md). The much larger
Machine corpus is maintained under `tests/fixtures/shared_state/dsl/` and
exercised by the test suite; this reference is the supported skill entry point
for the core patterns.
