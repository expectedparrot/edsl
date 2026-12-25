# Build and revise a saved survey

For optional settings, read `constructor_parameters` in `ep schema show --question-type TYPE` and apply fields with `ep surveys update-question FILE NAME --patch JSON`. Survey definitions govern question flow. Humanize schema controls pages, styling and Back navigation. Multi-participant dependencies use `edsl:edsl-orchestration`. Batch probabilities and typed model judgments use `edsl:edsl-judgment-evaluations`.

## Rendered prompts

| Intent | Operation |
| --- | --- |
| Explain an earlier rating | `ep surveys set-memory survey.ep --target why=rating` passes the original question and answer. |
| Recall preceding questions | `set-memory --lags 2` replaces the plan using saved order. Zero clears it. |
| Blind or narrow recall | `set-memory --clear-for rating --forget followup=region`. Combine `--clear-for` and new `--target` flags to replace one question’s memories. |
| Preserve braces in user text | `{{ reported.answer \| verbatim }}` in a simulated follow-up. Apply the filter last. |
| Give one question an independent judge | `ep surveys set-question-model survey.ep audit --service openai --model gpt-4o-mini --system-prompt "Apply the rubric."` preserves the answer type. Pipe or configure memory for evidence the judge needs. |
| Give selected questions a reminder | `ep surveys add-instruction survey.ep --name budget --text reminder.txt --for-question price_first --for-question price_revised` |
| Revise a reminder | `ep surveys update-instruction survey.ep budget --text revised.txt` keeps existing placements. Repeating `--for-question` sets its entire new scope. |

`ep surveys preview-prompt survey.ep audit --answers '{"application":"renewal"}'` shows the effective model, system and user text. For several respondents use `ep surveys check-prompts survey.ep --cases prompts.json --output report.csv`. Cases accept scenario, traits, answers and required or forbidden text. Bind `--rows visits.csv` fields with `{"$field":"column"}`. [Prompt case examples](prompt-cases.md)

## Constraints, dynamic choices and rehearsal

For one choice per grid row use `matrix`. For multiple choices per fixed row use `checkbox_matrix`. To show wording that differs from the saved row or column values, use [matrix labels](survey-reference.md#matrix-labels). When each column needs its own kind of input use `side_by_side`. For a sketch or curves drawn on a plot use `drawing` ([example](survey-reference.md#questiondrawing)). To generate matrix rows from a checkbox, pass `--param 'question_items={{ used.answer }}'` as the complete row list. A `NESTED_MATRIX_ROWS` warning supplies a patch. To restrict a follow-up menu to earlier selections, pass `--question-json '{"question_options":"{{ priorities.answer }}"}'` to `add-question`.

Hard checkbox limits require `min_selections`, `max_selections` and `permissive=false`. With permissive mode the count is advisory but choices must still come from the menu. Test saved constraints offline:

```bash
ep surveys check-answers survey.ep --cases checks.json --output audit.csv
ep surveys response-schema survey.ep quantity priorities --output contracts.json
```

A check case is `{"case_id":"zero","question":"quantity","answer":0,"expected":"accept"}` in a JSON array. The receipt includes normalized answers and mismatches. For scenario-dependent menus pass `--displayed-options menus.json` keyed by question name in actual display order. Cross-field constraints such as allocation totals need answer checks beyond JSON Schema.

Use `budget` with `budget_sum` for fixed allocations, `distribution` for probabilities and `demand` for quantities at each price. A raw budget reply such as `{"bus":75,"rail":25}` decodes to `[{"bus":75},{"rail":25}]`. [Probabilistic responses](probabilistic-responses.md)

```bash
ep jobs test-case study.ep --interview-index 0 --responses replies.json --expect answers.json -o checked.ep
ep jobs test-case study.ep --all -n 4 --responses replies.json -o rehearsal.ep
```

Both inputs map question names to values. Use `--expect-rejection QUESTION` for invalid boundaries and `jobs preview-prompt --expect-comments false` for count-only output. Omit `-n` for a saved treatment schedule’s planned iterations. Use `ep run study.ep --models readers.ep --local --output rehearsal.ep` to retain each test reader’s own replies.

## Revisions and routing

- `ep surveys rename-questions pilot.ep --rename homeward outbound --rename outbound homeward -o field.ep` applies one simultaneous mapping, including rule, piping and memory references. Use `rename-question` for a single name.
- `ep surveys replace-question intake.ep rating --question-json '{"type":"linear_scale","options":[1,2,3,4,5]}'` changes the type in place, preserving the name, position, routes and memory. Omitted wording is inherited. Supply the new type's required settings.
- `move-question --question entrance --before closing` moves a question with its routing and memory. `drop-question` updates shuffle and sampling settings and rejects a removal that leaves a surviving dependency or undersized pool.
- `rename-option pickup.ep method "Counter" "Staffed desk"` updates the option slot, pins, direct rule comparisons and simple Jinja comparisons. Inspect `data.option_rename` and `REVIEW_OPTION_WORDING` for wording requiring review.
- `ep surveys compose first.ep second.ep -o combined.ep` continues into the next module on normal completion. Explicit stops end the whole survey. Resolve duplicate names before composing.
- `ep surveys replace-rule survey.ep --question NAME --expression EXPR -o revised.ep` preserves the rule’s priority. Last matching rule in the same phase wins. Rehearse joins, exits and cutoff boundaries with `ep surveys check-paths revised.ep --cases paths.json`. [Path case format](question-path-cases.md) · [Checking routes](checking-survey-routes.md)
- `ep surveys diff pilot.ep --routes answers.json --route-csv paths.csv` compares paths for named answer histories. For one version use `check-paths --routes`. Use `ep surveys set-groups` to replace page boundaries. With `--schema` and `--page-csv`, check visible Humanize pages.
- For a complete interviewer guide use `ep surveys update-question survey.ep debrief --interview-guide-file moderator.md --max-turns 3`. For directions before a grouped page use `add-instruction --before FIRST_QUESTION` and check `item_order`.

## Randomization and inspection

Use the [design and Results field guide](randomization.md) to check execution support and denominators.

When a researcher asks for randomization, identify what varies and who shares the draw. Use `questions_to_randomize` for answer order, `option_sample_size` for a subset of choices, and `randomize_items` / `items_to_pin` for matrix rows. For matched model comparisons, `sample_questions`, `randomize_question_order`, and `randomize_scale_direction` share draws by agent/scenario/iteration. For a probabilistic path, route on a named `QuestionRandom` answer. For exact arm counts or a stable treatment per respondent, assign a precomputed schedule with `Jobs.set_treatment_assignment`. Verify the displayed choices, planned order, omitted questions, or treatment exposure in Results according to the design. See the [survey randomization recipes](https://docs.expectedparrot.com/en/latest/guides/survey_randomization).

For model surveys that branch on answers from shuffled questions, declare the named block with `survey.randomize_question_order("filters", ["natural", "rating"])`, then call `survey.add_block_exit_rule("filters", expression, next_question)`. The expression sees both named answers after either presentation order. Use an ordinary rule on an earlier question to bypass the entire block. Check the join with `ep surveys check-paths` and an `expected_path` such as `[{"any_order":["natural","rating"]},"followup","closing"]`. Inspect `randomization.planned_question_order` for the draw and [check exposure](randomization.md) separately.

For a different random subset on each multiple-choice interview, use `ep surveys update-question draft.ep NAME --patch '{"option_sample_size":2}' -o revised.ep`. Keep the original option template so new scenarios work. Each resolved list needs at least that many choices, with no duplicates. Sampling cannot be combined with pinned options. Check `ep results exposure results.ep --question NAME --options` for the recorded menu and one-based answer position. A null order match means comparison evidence is missing.

Use `set-option-randomization --add --question stall --pin-options '{"stall":["No preference"]}'` to extend an existing shuffle. Validate for stale pins or invariant shuffles. Dynamic menus in `data.option_order_check.requires_interview_data` need representative interviews. Use `ep surveys set-scale-direction-randomization` for a forward/backward web scale. An assigned direction alone cannot establish that a participant reached it. Inspect the response ID, assigned directions and displayed options using `scale_direction_results.human_results_example`.

`ep surveys set-block-order survey.ep --name sections --blocks '{"A":["a1","a2"],"B":["b1","b2"]}'` takes adjacent blocks in authored order. Use `--allowed-orders` to restrict permutations. A nested order’s blocks must fit inside one outer block. `randomization.planned_block_order` records the assignment shared across model variants for the same agent, scenario and iteration. [Counterbalancing](counterbalancing.md)

`ep surveys show survey.ep --markdown --expand-options` expands dropdowns. For an editable wording sheet, `ep surveys export-wording survey.ep --source-heading English --translation-heading Spanish --output wording.csv` preserves placeholders, line breaks and scale-anchor codes. Labeled matrix rows and columns export their labels instead of their keys. Inspect warnings for runtime-only text.

For signed revisions use `ep surveys questions survey.ep --ref COMMIT`. To identify a draft by known fields, `ep surveys find-revisions pilot.ep --question '{"question_text":"Why?"}' --output appendix.ep` exports only a unique match. Group fields for one question in the same JSON object.

`ep surveys diff master.ep north.ep south.ep --expect-field sessions permissive` checks every copy for missing or unexpected field edits. Inspect `field_check` and the before/after values. `removed_fields` describes removals in the candidate. Use `--instruction-csv` to compare reminders. `ep validate --file survey.ep --warnings-csv review.csv` exports routing label warnings after choice edits.

Validate a vendor programming proof with `ep validate --file proof.docx` before `ep surveys import-docx`. Ordinary Word questionnaires require reconstruction from the visible text. [Qualtrics URL and QSF imports](qualtrics-migration.md) · [Python constructors](survey-reference.md) · [Survey API contracts](full-reference.md) · [Composition contracts](composition-contracts.md)
