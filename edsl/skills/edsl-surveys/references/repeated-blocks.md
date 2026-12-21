# Repeated blocks, sampling and Loop & Merge

## Translate a brief into checks

Write down what the researcher expects to observe before choosing an API. Distinguish a row (one drink), a visit (one tasting), an interview and a shared study counter. Clarify whether a repeat across visits is allowed if the brief leaves that ambiguous.

| Researcher's request | Implementation | Check |
| --- | --- | --- |
| Ask about two of three drinks, each with a follow-up | Use one named block per drink with `survey.randomize_block_order(name, blocks, sample_size=2)`. | Exactly two different drinks appear. Each follow-up stays with its own drink. |
| Repeat the draw in a second round | Create disjoint question names, block names and order names for each visit in one Survey. | Both answers survive if a drink recurs. Replaying an attempt preserves its draws. |
| Use a name on the next page of each visit | [Pipe the submitted answer within each shuffled block](visit-pipes.md). | Enter different names and reverse the order. Each follow-up uses its own name. |
| Ask why only after Yes | Add a skip rule on the reason question that reads the same visit's answer for that drink. | Reverse Yes and No between visits. The follow-up switches visits. |
| Ask about two of the drinks checked earlier | [Shuffle candidates, filter by the earlier answer, then take up to two](eligible-loop-sample.md). A fixed two-row sample followed by skips can underfill. | Try zero, one and three eligible drinks. Expect zero, one and two rows. |
| Keep treatment counts balanced across people | Use shared state with a stable scope and respondent identity. Decide whether to count assignments, admissions or completions. | Retry the same respondent, then start a different one. Check both the route and the count. |

## Build an independent draw for each visit

For two rounds, make one Survey containing all candidate questions. Use identifiers such as `first_tea_tried`, `first_tea_reason` and `second_tea_tried`. For each round, put the question pairs in a dictionary in authored order. For example, after creating the questions for both rounds, configure the first round like this.

```python
blocks = {
    "first_tea": ["first_tea_tried", "first_tea_reason"],
    "first_coffee": ["first_coffee_tried", "first_coffee_reason"],
    "first_juice": ["first_juice_tried", "first_juice_reason"],
}
for tried, reason in blocks.values():
    survey.add_skip_rule(reason, "{{ " + tried + ".answer }} == 'No'")
survey.randomize_block_order("first", blocks, sample_size=2)
```

Repeat with the second round's identifiers. See the [complete Python example](https://docs.expectedparrot.com/en/latest/surveys#repeat-a-sampled-block-in-two-rounds). For a QSF export use the [import workflow](qualtrics-migration.md) and inspect the generated assignments before adding any policy.

## Test what the respondent sees

Save and reload the Survey. Draw several plans with `survey.draw_question_plan(sampling_seed=7, order_seed=11)`, varying the seeds between attempts. Each plan should contain four intact pairs. Pass its `order` and `unselected` to `next_question_with_instructions` for the whole attempt. Supply prior answers under keys such as `first_tea_tried.answer`. Check which questions actually appear.

With Yes throughout round one and No throughout round two, expect four questions then two. Reverse those answers and expect two then four. Also try mixed answers within a round. A follow-up must read its own drink's answer even when another drink was shown first. For a human survey, replay in Coopr and refresh mid-round. Record the checks you actually ran and any untested runtime behavior.
