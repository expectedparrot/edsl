# Checking survey routes

For a saved survey with routing rules or shuffled blocks, `ep surveys questions` and `ep surveys show` include a `path_check.command_template`. Supply your own cases file. A passing check establishes agreement with those expectations.

Write examples from the research brief before implementing its skip or stop rules. Each `expected_path` lists every question this respondent should see, in order, through the end. For a survey with consent and two follow-up routes, save a file named `paths.json`:

```json
{
  "cases": [
    {"name": "declines", "answers": {"consent": "No"}, "expected_path": ["consent"]},
    {"name": "needs help", "answers": {"consent": "Yes", "rating": 0}, "expected_path": ["consent", "rating", "urgent", "closing"]},
    {"name": "just above cutoff", "answers": {"consent": "Yes", "rating": 3.5}, "expected_path": ["consent", "rating", "routine", "closing"]}
  ]
}
```

```bash
ep surveys check-paths survey.ep --cases paths.json
```

Supply answers for visited questions used in routing rules. Other answers are optional. Optional `scenario` and `agent` objects provide values for context-dependent rules. The checker uses only answers from questions reached so far and verifies the end of the interview. A mismatch returns exit code 5 and the first divergence for each failing case in `error.details`. For example, a broad fallback might send the “needs help” respondent from `rating` to `routine` when the brief requires `urgent`. Correct the rule and rerun the cases.

To repair a checkbox follow-up, change the existing skip condition on the write-in question. This example shows the write-in whenever the respondent selected Other, including alongside another choice.

```bash
ep surveys show draft.ep
ep surveys replace-rule draft.ep --question write_in --expression "'Other' not in {{ amenities.answer }}" --output final.ep
ep surveys check-paths final.ep --cases paths.json
```

The edit preserves the rule’s priority, evaluation phase, and destination. If the question has several custom rules, select one using `--when before|after`, `--priority`, or `--match-expression` with the exact old condition. For an after-answer rule, `--next` can change the destination to another question or `EndOfSurvey`. Omit `--output` to update the source package.

If two screeners are shuffled, group their names into one `any_order` step. For example, the path below requires both screeners, followed immediately by the equipment question and the closing. Seeing a second follow-up also fails the check. A skip rule can send one group past a question while the other group still gets both consecutive questions. Give each group its own expected path from the brief; keep those expectations when checking a repaired file.

```json
{"cases":[{"name":"power loss and restart","answers":{"outage":"Yes","restart":"Yes"},"expected_path":[{"any_order":["outage","restart"]},"equipment","closing"]}]}
```

The names must match one complete question-order block in the saved survey. Supply answers by question name. An early-exit case can omit the entire block. The checker reports a reached block as one `any_order` step. For the order drawn in a particular interview, inspect `randomization.planned_question_order` in Results. See [how to check exposure](randomization.md).

The check walks local, question-level skip and stop rules without inference. Use `--schema` and `--paths` for grouped browser pages. A rule expression that draws a random value can take a different path on a later run.

For a survey that shuffles blocks or questions, or samples questions, the route depends on what each respondent drew. A case can name it with `block_order`, `question_order` (every question, in the order shown), or `sampled_questions`:

```json
{"cases": [
  {"name": "B first, declines", "block_order": {"sections": ["B", "A"]}, "answers": {"b1": "No"}, "expected_path": ["intro", "b1"]},
  {"name": "agrees", "answers": {"b1": "Yes"}, "expected_path": ["intro", "a1", "a2", "b1", "debrief"]}
]}
```

`block_order` maps each block order's name to its blocks in the order shown; for a survey with one block order, a plain list also works. A case that names nothing must hold in every permitted order. The second case above fails for the order B, A, and the failure reports that `block_order`. Orders a case leaves open multiply together toward the limit below. With more than 24 permitted orders, a case must name the one it is about, or the command returns a usage error.
