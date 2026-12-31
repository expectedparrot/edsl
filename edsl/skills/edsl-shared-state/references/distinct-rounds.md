# Randomize blocks without repeats across rounds

Draw a different show each round with one balanced and one uniform draw.
Balance the first of three shows across listeners. Draw the second uniformly from the two
remaining shows. Ask for a rating in the first round and a headline in
the second.

To randomize which articles are shown without repeats, use article IDs in place of show IDs. Keep the round IDs tied to the tasks, such as rating the first article and writing a headline for the second.

Use one allocator for both rounds so the second draw knows which show
the listener already saw. Two independent allocators can repeat a show.
For one sample with no differences between rounds, use a single
[balanced sample](balanced-randomizers.md) instead.

## Build the survey

Run in a fresh directory. Give each round a stable identifier. Use the same
respondent ID and state scope on both visits. Each read returns a private
mapping from visited round IDs to assignments.

```python
from edsl import QuestionCompute, QuestionFreeText, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, current

machine = balanced_allocator(
    ["music", "sports", "travel"],
    rounds=["rating", "headline"], uniform_rounds=["headline"],
)
draw = SharedStateMap(SharedState(shows=machine)).by("listener-study").shows

def reserve(key):
    return [
        draw.allocate(respondent_id=current.agent.respondent_id, round_id=key),
        draw.read(),
        QuestionCompute(
            question_name=key + "_show", result_type="text",
            question_text="{{ shared_state.shows.alternatives['" + key + "'] }}",
        ),
    ]

survey = Survey([
    *reserve("rating"),
    QuestionFreeText(question_name="rating", question_text="How would you rate the {{ rating_show.answer }} show?"),
    *reserve("headline"),
    QuestionFreeText(question_name="headline", question_text="Suggest a headline for the {{ headline_show.answer }} show."),
])
survey.git.save("shows.ep", sync_coop=False)
```

Run `ep surveys show shows.ep`. In `data.balanced_allocations`, both draws
must have the same `state_id`, `machine` and `scope_group`, with different `round_id`
values. Only `headline` should have `uniform` set to true.

## Rehearse six listeners

Reopen the saved survey and run the following code with fresh local state.
Check both the assignments and the prompts that each listener received.

```python
from collections import Counter
from edsl import Agent, AgentList, Model, Survey

listeners = AgentList()
for index in range(6):
    person = Agent(traits={"respondent_id": str(index)})
    listeners.append(person)

survey = Survey.git.load("shows.ep", sync_coop=False)
results = survey.by(listeners).by(Model("test", canned_response="ok")).run(
    cache=False, disable_remote_inference=True, disable_remote_cache=True,
    progress_bar=False, stop_on_exceptions=True,
)
counts = Counter()
for row in results:
    first, second = row.answer["rating_show"], row.answer["headline_show"]
    assert first != second
    assert second in {"music", "sports", "travel"}
    counts[first] += 1
    for key, show in [("rating", first), ("headline", second)]:
        assert row.answer[key] == "ok"
        assert show in row["prompt"][key + "_user_prompt"].text
assert counts == {"music": 2, "sports": 2, "travel": 2}
```

The first round always has all three shows available in this design.
The second records reservations without using counts to select a show.
When rounds are shuffled, each draw excludes earlier reservations in the
actual visit order. Eligibility can then prevent exact balance even in a
balanced round. Repeating a round with the same identity and persistent
state returns its original assignment.

Use one choice per round, at most as many rounds as alternatives. The
allocator supplies eligibility automatically. For eligibility from an
answer to a screener, see the [eligible pool example](eligible-randomizers.md).
