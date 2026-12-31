# Shuffle rounds from independent story pools without repeats

Ask each reader to rate one city story and one nature story, then write a
headline for a different story from each pool. Shuffle all four tasks so a
headline can come first. Balance assignments across readers within each task.

Give each pool its own allocator. All tasks drawing from the same pool share
a history for that reader. Use stable task IDs even as the order changes.
If a story belongs to both pools, separate histories could show it twice.
Use [one shared history](distinct-rounds.md) when the pools are identical.

## Assign labels before a rating task

For a brief like “pick three different descriptions per topic, then use each
in a slider label,” let each topic own a pool of descriptions and each
rating slot have a round ID. Put the reservation and read before a
`QuestionCompute` with `result_type="text"`. Use the private
`alternatives[round_id]` value as the answer. Keep those computations
in shuffled blocks before the ratings if assignment happens up front.
Use `{{ description_1.answer | verbatim }}` in the first numerical
prompt. Select the slider format in Humanize. Use a separate draw for
which topic to show if the study assigns all descriptions before choosing
a topic. Verify the same descriptions on refresh and different orders
for different readers.

## Build and save

Run in an empty directory. Keep each reservation, read, chosen ID and
reader prompt together when the blocks move.

```python
from edsl import QuestionCompute, QuestionFreeText, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, current

pools = {"city": ["Trams", "Markets", "Towers"],
         "nature": ["Rivers", "Forests", "Caves"]}
tasks = {"rate": "Rate the story", "headline": "Write a headline for"}
steps, blocks = [], {}
for pool, stories in pools.items():
    machine = balanced_allocator(stories, rounds=list(tasks))
    state = SharedStateMap(SharedState(**{pool: machine}))
    draw = getattr(state.by("readers"), pool)
    for task, prompt in tasks.items():
        key = pool + "_" + task
        chosen = key + "_story"
        blocks[key] = [chosen, key]
        steps.extend([
            draw.allocate(respondent_id=current.agent.respondent_id, round_id=task),
            draw.read(),
            QuestionCompute(
                question_name=chosen, result_type="text",
                question_text="{{ shared_state." + pool + ".alternatives['" + task + "'] }}",
            ),
            QuestionFreeText(question_name=key,
                             question_text=prompt + " {{ " + chosen + ".answer }}."),
        ])

survey = Survey(steps)
survey.randomize_block_order("tasks", blocks)
survey.git.save("stories.ep", sync_coop=False)
```

Run `ep surveys show stories.ep`. In `data.balanced_allocations`, check
for two histories keyed by `state_id`, `machine` and `scope_group`.
Each should contain both `rate` and `headline` round IDs.

## Reopen and rehearse

Check that the plan can interleave the pools. Run each reader twice
and check the assignment, the rendered prompt and the retry.

```python
from edsl import Agent, AgentList, Model, Survey

survey = Survey.git.load("stories.ep", sync_coop=False)
orders = [survey.draw_question_plan(order_seed=i)["block_order"]["tasks"]
          for i in range(32)]
assert any(order[0].split("_")[0] != order[1].split("_")[0] for order in orders)
assert any(order[0].endswith("_headline") for order in orders)
ids = ["a", "b", "c"]
people = AgentList([Agent(traits={"respondent_id": i}) for i in ids + ids])
results = survey.by(people).by(Model("test", canned_response="ok")).run(
    cache=False, disable_remote_inference=True, disable_remote_cache=True,
    progress_bar=False, stop_on_exceptions=True,
)
visits = {}
for row in results:
    reader = row.agent.traits["respondent_id"]
    for pool, stories in [("city", {"Trams", "Markets", "Towers"}),
                          ("nature", {"Rivers", "Forests", "Caves"})]:
        selected = set()
        for task in ("rate", "headline"):
            key = pool + "_" + task
            story = row.answer[key + "_story"]
            assert story in stories and story not in selected
            selected.add(story)
            assert visits.setdefault((reader, key), story) == story
            assert row.answer[key] == "ok"
            assert story in row["prompt"][key + "_user_prompt"].text
assert len(results) == 6 and len(visits) == 12
```

Each round excludes items already reserved for this reader in its pool.
That can prevent exact balance. To draw uniformly for headlines, add
`uniform_rounds=["headline"]` to each allocator. For live retries, retain
the saved survey, persistent state, scope and respondent ID.
