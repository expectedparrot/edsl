# Nested randomizers and block sampling

Sample topics and then sample questions inside selected topics.
The CLI example gives one topic an inner draw. The Python example gives
every topic its own inner draw.

## Save a flag for each selected topic

Suppose you balance four of nineteen topics, show one of six examples within each selected topic, then display a debrief for those topics. Use one shared-state allocator for the four topics. Derive each topic flag from that reservation using `QuestionCompute`. For a pipe-delimited answer, test the complete token `'|1|'` so topic 1 cannot match topic 11. Use a separate allocator per topic for the six examples. Guard the inner allocator and all of its questions with the same membership test. Use block order to shuffle the groups.

After a QSF import, match `data.group_membership_fields` to `data.allocations` by flow ID. Reopen the survey with the same respondent ID and verify that four topics have flags, only those four inner allocators ran, and the debrief uses those same flags. See `ep skills show edsl-shared-state --reference references/balanced-randomizers.md` for the allocator code.

## Show two topics and sample drinks only inside the products topic

Use two draws to sample topics and then sample drinks within products.
Pick two of three topics in random order. Only when products is selected,
ask about two of three drinks in random order. Keep both drink questions
together. Everyone sees the final question.

The topic draw has three equally likely pairs. Each drink is shown with
probability 2/3 × 2/3 = 4/9. Drawing directly from five questions changes
those probabilities and can split the product questions.

Start in a fresh directory. Use the question names as stable answer keys.
List the blocks in the same order as their questions in the saved survey.

```sh
ep surveys create --question-type free_text --question-name tea --question-text "How was the tea?" --output feedback.ep
ep surveys add-question feedback.ep --question-type free_text --question-name coffee --question-text "How was the coffee?"
ep surveys add-question feedback.ep --question-type free_text --question-name juice --question-text "How was the juice?"
ep surveys add-question feedback.ep --question-type free_text --question-name service --question-text "How was the service?"
ep surveys add-question feedback.ep --question-type free_text --question-name price --question-text "How were the prices?"
ep surveys add-question feedback.ep --question-type free_text --question-name finish --question-text "What else should we know?"
ep surveys set-block-order feedback.ep --name topics --sample-size 2 --blocks '{"products":["tea","coffee","juice"],"staff":["service"],"cost":["price"]}'
ep surveys set-block-order feedback.ep --name drinks --sample-size 2 --blocks '{"T":["tea"],"C":["coffee"],"J":["juice"]}'
ep surveys show feedback.ep
```

Check both entries under `question_order.block_order`. Each should have
`sample_size` equal to 2. Verify that `data.block_order_parents.drinks`
has `parent_order` equal to `topics` and `parent_block` equal to `products`.
If the entry is missing, check that the drinks are all inside products.

This is a uniform draw without replacement.
Omit `--sample-size` to show every block. To sample sections and shuffle all pages inside each one, set `--sample-size` only on the outer draw. Use one inner block per page. If eligibility varies by respondent, [filter before limiting the draw](eligible-loop-sample.md). To restrict the possible sequences
when showing all blocks, use `--allowed-orders`.

## Verify both paths

Save these cases as `paths.json`. When the parent omits products, leave out
the drinks order. The child has no draw in that interview.

```json
{"cases":[
  {"name":"products selected","block_order":{"topics":["staff","products"],"drinks":["J","T"]},"expected_path":["service","juice","tea","finish"]},
  {"name":"products omitted","block_order":{"topics":["cost","staff"]},"expected_path":["price","service","finish"]}
]}
```

```sh
ep surveys check-paths feedback.ep --cases paths.json
```

Inspect `randomization.planned_block_order` in a test run. Compare the plan
with `randomization.exposure_order` to catch early exits. A blank answer
alone cannot establish which pages were shown.

## Sample questions inside every selected topic

Suppose shoppers get two of three topics at random and answer two of
three questions in each selected topic. Keep the four questions in
two adjacent pairs. Give each topic its own inner order with a unique
name. In the CLI, repeat `ep surveys set-block-order` for each topic
using only that topic's items. Here is the same construction in Python.

Run in a fresh directory. Reopen the saved file and check that only
the two chosen topics have inner draws. Set both seeds to replay the
selection and presentation order.

```python
from edsl import QuestionFreeText, Survey

topics = {"food": ["soup", "salad", "toast"],
          "drinks": ["tea", "coffee", "juice"],
          "service": ["greeting", "wait", "checkout"]}

def rehearse(filename, topic_count=None, question_count=None):
    survey = Survey([
        QuestionFreeText(question_name=item, question_text=f"How was the {item}?")
        for items in topics.values() for item in items
    ])
    survey.randomize_block_order("sections", topics, sample_size=topic_count)
    for topic, items in topics.items():
        survey.randomize_block_order(
            f"{topic}_items", {item: [item] for item in items}, sample_size=question_count
        )
    survey.git.save(filename, sync_coop=False)
    saved = Survey.git.load(filename, sync_coop=False)
    samples = set()
    for seed in range(256):
        plan = saved.draw_question_plan(sampling_seed=seed, order_seed=seed)
        draws = plan["block_order"]
        chosen = draws["sections"]
        assert len(set(chosen)) == len(chosen) == (topic_count or len(topics))
        assert set(draws) == {"sections", *(f"{topic}_items" for topic in chosen)}
        expected = []
        for topic in chosen:
            items = draws[f"{topic}_items"]
            assert len(set(items)) == len(items) == (question_count or len(topics[topic]))
            assert set(items) <= set(topics[topic])
            expected.extend(items)
        assert plan["order"] == expected
        samples.add(frozenset(expected))
    return samples

samples = rehearse("shopping.ep", topic_count=2, question_count=2)
assert len(samples) == 27
assert len(rehearse("all_topics.ep", question_count=2)) == 27
assert len(rehearse("all_questions.ep", topic_count=2)) == 3
```

There are three possible pairs of topics and three pairs of questions
per topic. The rehearsal covers all 3 × 3 × 3 = 27 sets of four
questions, ignoring order when counting sets. It checks the order
separately for every plan. These are planned questions. If you add
skip rules, check which questions respondents actually reach too.

## Sample at just one level

Ask how many topics each person gets and how many questions they answer
per topic. Omit `--sample-size` at any level that keeps every member.
Both variants above serve six questions, but they have different coverage.

| Saved survey | Topics per person | Questions per topic | Possible sets |
| --- | --- | --- | --- |
| `shopping.ep` | 2 | 2 | 3 × 3 × 3 = 27 |
| `all_topics.ep` | All 3 | 2 | 3 × 3 × 3 = 27 |
| `all_questions.ep` | 2 | All 3 | 3 |

For instance, “shuffle the sections and ask two random questions in each”
maps to `all_topics.ep`. Check that every section has a draw on every
interview. To keep everything at both levels, use [nested shuffles](nested-shuffles.md).

Run `ep surveys show shopping.ep` and look for three entries under
`data.block_order_parents`. Each should identify `sections` as its
parent order and its own topic as the parent block.

## Build balanced samples without a QSF

For the same brief with balanced counts across respondents, run
`ep skills show edsl-shared-state --reference references/balanced-randomizers.md`.
This example builds the survey in Python and checks the saved design with
`ep surveys show`. The rehearsal covers both entry and omission.

## Import balanced samples from Qualtrics

When the study requests even presentation, use the original QSF and a
persistent shared-state backend. Have each participant supply a stable
`agent.respondent_id`. For a source that balances both draws, run

```sh
ep surveys import-qsf feedback.qsf --allocation-scope feedback-study --strict --output balanced.ep
```

Inspect `data.allocations` for two `balanced_block_subset` records. Check
their distinct `flow_id` and `state_id` values, `sample_size`, and the
child's `eligibility`. Verify that a skipped child creates no reservation.
A repeated visit with the same respondent ID must reuse the original
reservation. Keep the saved package and its backend when resuming.
`set-block-order --sample-size` draws independently and does not balance
counts across participants. See [QSF migration](qualtrics-migration.md)
for the full audit, including eligibility checks and external inputs.

If the source has more draws than `data.allocations`, check
`data.scenario_attachment.randomizer_flow_id` first. A leading field draw can supply a
balanced set of scenarios. Match its `scenario_list` entry in the
report's `assignments` by `flow_id`. Then look up the top-level IDs from
`data.after_end_flow_ids` in the report's `source.flow`.
A draw after an unconditional root stop never runs. A child omitted by a
parent selection is different. Its allocator remains in the design and
runs for respondents who enter its parent. Check unresolved diagnostics
before concluding that a missing draw was unreachable.

## Check values recorded after a nested draw

For a uniform or balanced pick-one group, inspect `data.arm_writes` in order.
Group the entries by `arm_flow_id`. On balanced draws also match
`data.allocations[].alternatives[].write_branches` to `branch_flow_id` in
the import report's `assignments`. For each `conditional_literal_write`,
inspect the answer to `condition_question`. A skipped marker must leave
the previous field value intact. The last assignment for a field names
its final answer in `fields`.

For example, one group draws a red or blue message, shuffles both ratings
blocks, then records the color. The control group skips the draw. Rehearse
all three paths after saving and reopening the survey. Check that both
ratings appear for either color, that control reserves no color, and that
a “red was not displayed” write inside the color group never runs for
control.

If a brief asks to name the color in each rating prompt, put the field
computation immediately after the stimulus and before the shuffled ratings.
Guard the branch marker by group membership and exposure. Let its value
computation run on both paths so an unselected group forwards the prior
value. Render each rating using the latest field name available before
that page. Test both orders and a control path that skips both ratings.
