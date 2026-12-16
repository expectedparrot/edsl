# Independent balanced samples

Shuffle independent balanced samples and set flags for later questions.

Each visitor reviews two of three drinks and two of three snacks. Balance
exposure separately in each category. Run both draws in random order and
use the flags to decide which questions to ask at the end.

Give each category its own allocator. Move its reservation and flags
together. Every visitor reaches both allocators. For a second sample
only when a particular category wins, use [nested draws](balanced-randomizers.md).

## Check a Qualtrics import

With `ep surveys import-qsf --allocation-scope study`, inspect
`data.shuffled_treatments`. Match each inner flow ID in
`treatment_sections` to its moving block. Look up its own state ID in
`data.allocations`. An additional draw inside one alternative needs its
own state ID too. Give eight visitors a choice of two balanced categories,
then a choice of two balanced items within the assigned category. Expect
eight category reservations and four reservations in each child allocator.
Reopening a page for the same visitor must keep those counts unchanged.

For screened sections, put each eligibility question before the shuffle.
Use the same skip condition on the section's random numbers, allocation
and pages. An independent integer draw inside an alternative needs a
`QuestionRandom` and a `QuestionCompute` with an additional skip condition
for the unselected alternative. Keep these questions in the moving block.
A draw listed in `alternatives[].integer_fields` uses no shared counter.
Try a visitor eligible for no sections and another eligible for only one.
Check that only the latter reserves a treatment, exactly once on resume.

When the selected page records a code on completion, check
`fields_after_blocks` and compare the saved field to the page actually
served. A skipped sibling must forward the earlier value. Keep fields that
both sections read and overwrite out of this independent design.

## Build the survey

Run this in an empty directory. Use stable option IDs without `|`.
The delimiters keep a selection of `tea` distinct from `iced_tea`.

```python
from edsl import QuestionCompute, QuestionFreeText, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, current
from edsl.sharedstate.balanced_allocation import allocation_answer_template

menus = {"drinks": ["tea", "iced_tea", "coffee"], "snacks": ["soup", "fruit", "bread"]}
steps, blocks, ratings = [], {}, []
for name, items in menus.items():
    state = SharedStateMap(SharedState(**{name: balanced_allocator(items, sample_size=2)}))
    draw = getattr(state.by("cafe"), name)
    steps.extend([
        draw.allocate(respondent_id=current.agent.respondent_id),
        draw.read(),
        QuestionCompute(question_name=name, result_type="text",
                        question_text=allocation_answer_template(name, 2)),
    ])
    blocks[name + "_draw"] = [name]
    for item in items:
        flag = "show_" + item
        blocks[name + "_draw"].append(flag)
        steps.append(QuestionCompute(
            question_name=flag, result_type="text",
            question_text="{{ 'yes' if '|" + item + "|' in " + name + ".answer else 'no' }}",
        ))
        ratings.append(QuestionFreeText(question_name=item,
                       question_text="How was the " + item.replace("_", " ") + "?"))

survey = Survey(steps + ratings)
survey.randomize_block_order("menus", blocks)
for name in menus:
    survey.add_stop_rule(name, "not {{ " + name + ".answer }}")
for question in ratings:
    item = question.question_name
    survey.add_skip_rule(item, "{{ show_" + item + ".answer }} != 'yes'")
survey.git.save("menus.ep", sync_coop=False)
```

Run `ep surveys show menus.ep`. Check that `data.balanced_allocations`
lists two state IDs and a sample size of two for each draw.
Leave `sample_size` off the outer block order so both draws run.

## Rehearse six visitors and their retries

```python
from collections import Counter
from edsl import Agent, AgentList, Model, Survey

saved = Survey.git.load("menus.ep", sync_coop=False)
orders = {tuple(saved.draw_question_plan(order_seed=i)["block_order"]["menus"])
          for i in range(32)}
assert orders == {("drinks_draw", "snacks_draw"), ("snacks_draw", "drinks_draw")}
ids = [str(i) for i in range(6)]
people = AgentList([Agent(traits={"respondent_id": i}) for i in ids + ids])
results = saved.by(people).by(Model("test", canned_response="ok")).run(
    cache=False, disable_remote_inference=True, disable_remote_cache=True,
    progress_bar=False, stop_on_exceptions=True,
)
visits = {}
for row in results:
    answers = row.answer
    chosen = set()
    for draw in ("drinks", "snacks"):
        pair = set(answers[draw].strip("|").split("|"))
        assert len(pair) == 2
        chosen.update(pair)
    person = row.agent.traits["respondent_id"]
    assert visits.setdefault(person, chosen) == chosen
    assert len(chosen) == 4
    for item in ("tea", "iced_tea", "coffee", "soup", "fruit", "bread"):
        assert (answers["show_" + item] == "yes") == (item in chosen)
        assert (answers.get(item) == "ok") == (item in chosen)
counts = Counter(item for choices in visits.values() for item in choices)
assert len(results) == 12 and len(counts) == 6 and set(counts.values()) == {4}
```

Counts measure assignments at entry. For live retries keep a persistent
backend, the same saved survey, scope and respondent ID. Check actual
exposure separately if people may leave early.

## Inspect a QSF import

Run `ep surveys import-qsf study.qsf --allocation-scope cafe --output study.ep`.
Group the `balanced_subset_writes` entries in `data.allocations` by
`parent_flow_id`. Check the selected alternative IDs against `fields` and
the questions reached. Unselected fields retain their earlier default or
start empty when listed in `blank_defaults`. Review overlapping writes,
partial outer draws and values computed from a sibling draw.
