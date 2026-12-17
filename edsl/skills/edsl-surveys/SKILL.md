---
name: edsl-surveys
description: Build EDSL surveys with question types, routing, piping, memory, nested randomizers, and whole-block randomization. For follow-ups explaining a decision, use set-memory --target FOLLOWUP=PRIOR to include the earlier question and answer.
tags: [edsl, surveys]
---

# Build an EDSL survey

For a questionnaire audit, use `ep surveys audit survey.ep` to read the instrument and the offline reviewer brief. Identify the likely effect on answers and check whether each proposed edit preserves the original measure. Preview all findings, then apply the selected edits in one command. For routine revisions across multiple questions, use `ep surveys update-questions survey.ep --patches patches.json`. See [Questionnaire review and bulk edits](references/questionnaire-review.md) for the file format and examples.

Before changing how a question works, run `ep schema show --question-type TYPE`. Read `constructor_parameters` for optional settings absent from the example. Apply the intended field with `ep surveys update-question FILE NAME --patch JSON`, then reopen the saved question to check it. A single-question response from `ep surveys questions` also lists its optional parameter names.

Web presentation and respondent navigation (pages, styling, the Back button) are configured in a Humanize schema. Use `ep humanize schema create --help` for local edits to those settings.

Use this skill for EDSL API questions about survey construction and for implementing survey objects. Check installed-version help and schemas when CLI details may differ.

When someone asks for a survey draft, save it as a local `.ep` file. Reopen it with `ep surveys show survey.ep` (use the filename you saved), check the questions, and give the researcher the file path. If they haven’t said how they’ll use it, offer to pilot it with simulated respondents or send it to people by link or email. Wait for their choice before running or sharing the survey.

When different participants own steps and one waits for another’s answer, use a respondent workflow. A Survey describes the questions one respondent answers. A `WorkflowExperiment` assigns each step to a participant, can release independent steps together and can skip optional steps. Read `ep skills show edsl-orchestration --reference SKILL.md`. Rehearse the saved definition with the supplied `step`, `participant`, and `answers` rows using `ep orchestration run --file experiment.json --responses responses.json --output rehearsal/`.

For TypeSafe judgments or option probabilities in a batched Evaluation, use `ep skills show edsl-judgment-evaluations --reference SKILL.md`. Verify the delivered workload with `ep validate --file review.ep --type evaluation`.

EDSL questions are stateless by default. To reuse an earlier answer in later wording, pipe it with `{{ question_name.answer }}`.

When a respondent must **explain a rating or decision**, give the follow-up targeted memory of the question that elicited it. For example, after adding a free-text question named `why` following `rating`, run `ep surveys set-memory survey.ep --target why=rating` (Python: `survey.add_targeted_memory("why", "rating")`). The follow-up receives the earlier question and its answer, including scenario details rendered in that question. If essential details appeared elsewhere, include those details explicitly. Inspect a saved follow-up prompt and check for both the actual answer and the evidence the respondent saw.

For a rolling conversation, `ep surveys set-memory diary.ep --lags 2 -o rehearsal.ep` replaces the existing plan with the two preceding questions in saved order. Set `--lags 0` for independent questions. Apply `--clear-for` and `--target` in the same command for an exception such as a closing summary.

To edit an existing memory plan, inspect `memory_plan` with `ep surveys show`. Use `ep surveys set-memory survey.ep --clear-for rating --forget followup=region --output revised.ep` to blind one question and remove one answer from another. To replace all memories of a question, combine `--clear-for` with repeated `--target FOCAL=PRIOR`. Verify the rendered prompts with `ep surveys preview-prompt`, supplying earlier `--answers` and repeating `--expect-text` or `--forbid-text` for distinctive sample values.

For a separate auditor or judge on one item, keep the original question type. Use `ep surveys set-question-model survey.ep audit --service openai --model gpt-4o-mini --system-prompt "Apply the eligibility criteria."`. Pipe the earlier choice into the audit question or configure targeted memory. Reopen the package with `ep surveys preview-prompt survey.ep audit --answers '{"application":"renewal"}'` and check the model, system prompt, and actual choice in the user prompt.

For directions on a grouped browser page, use `ep surveys add-instruction survey.ep --name directions --text "Count visits during the past month." --before clinic_visits`. Group the questions using their names. Inspect `item_order` in `ep surveys show survey.ep` to verify that the instruction precedes the first question on the intended page.

To [shuffle budget rows](references/shuffled-budgets.md), use stable keys, set option randomization and verify each amount by key across all orders.

To [divide a fixed budget between earlier answers](references/budget-labels.md), keep stable option keys, pipe the names into labels with `verbatim` and test repeated names and invalid totals.

To [balance a subset of eligible blocks](../edsl-shared-state/references/eligible-block-samples.md), reserve the sample once and shuffle whole blocks. Test that later follow-ups match the blocks actually shown.

When a brief mentions eligibility, identify what happens to someone who fails the screen. They may skip the draw, keep the assignment and skip a page, or qualify for fewer alternatives. For [balanced assignment among eligible alternatives](../edsl-shared-state/references/eligible-randomizers.md), filter the pool before reserving and check that an empty pool consumes no reservation.

To [screen before a uniform draw](references/screened-draws.md), check the common entry condition before drawing. Rehearse both orders of a movable section and check that ineligible respondents have no assignment.

To [compare two bids and draw one eligible block](references/numeric-draws.md), filter the alternatives before drawing, then shuffle the chosen pages. Check ties, missing bids and an empty pool.

To [shuffle eligible pages within a selected arm](references/conditional-arm-shuffles.md), sample one outer block and shuffle all its pages. Place the screener before the draw. Check both page orders, both screener answers and the control arm.

To [retain the code of the last section visited](references/last-eligible-page.md), combine the saved block positions with the eligibility rules. Test a skipped final section and an empty path.

For [a stop at a random position](references/randomized-endings.md), shuffle a hidden compute marker with the optional sections. Verify the served prefix for every possible stop position. For a pick-one exit, check which marker actually received an answer and which alternatives were skipped.

For a follow-up after every shuffled rating matches a target, use [a rule across all rows](references/all-loop-ratings.md). Check both orders, a missing answer and a mismatch in either position.

For a draw from submitted form entries, give each field its own ID and use the [form variation](references/eligible-loop-sample.md). Equal names in two fields represent two eligible visits.

For [picture options](references/picture-options.md), keep one answer key per choice and put all the files in one scenario. Use `option_content` to bind each key to its text and images. Verify that a sample sends only the displayed files and that the follow-up uses the selected key.

To [sample answer options and branch on a selection](references/sampled-options.md), pass `--option-sample-size` to `ep surveys create` or `ep surveys add-question` for a multiple-choice question. Test the saved rule for each answer, then verify displayed options and decoded answers in a local run.

To [sample from earlier checkbox selections](references/eligible-loop-sample.md), shuffle every candidate, filter by the answer, then limit the list. Rehearse a respondent who checked only the last option in the saved order. If the brief also asks to shuffle pages inside eligible sections, add one full inner order per section. The same recipe checks all 48 plans.

When a rating scale names a balanced treatment, [reuse the saved assignment in the passage and matrix labels](../edsl-shared-state/references/treatment-scales.md). Check every arm after reopening.

To [route on a sampled price and a respondent’s bid](references/sampled-thresholds.md), save the price once, use it for both branches and check equality, zero and missing answers after reopening.

For unequal probabilities, [draw a ticket and shuffle pages in each arm](references/integer-routes.md). Check every boundary, including gaps and overlaps. Use shared state for balancing across people.

For a name or text answer repeated on the next page of a shuffled visit, use [submitted text inside each visit](references/visit-pipes.md). Keep both pages together and test both orders with different names.

For a live follow-up inside Loop & Merge, use [shuffled pages with same-page follow-ups](references/live-loop-rows.md). Verify separate answer names per row, paired Humanize conditions and skip rules, and both orders after reopening the survey.

For a natural-language brief involving repeated blocks, Loop & Merge, sampling or quotas, use [Repeated survey blocks and eligibility](references/repeated-blocks.md). Identify the unit of a draw, when eligibility is learned and which answers must remain separate.

When a researcher asks for randomization, identify what varies and who shares the draw. Use `questions_to_randomize` for answer order, `option_sample_size` for a subset of choices, and `randomize_items` / `items_to_pin` for matrix rows. For matched model comparisons, `sample_questions`, `randomize_question_order`, and `randomize_scale_direction` share draws by agent/scenario/iteration. For a probabilistic path, route on a named `QuestionRandom` answer. For exact arm counts or a stable treatment per respondent, assign a precomputed schedule with `Jobs.set_treatment_assignment`. Verify the displayed choices, planned order, omitted questions, or treatment exposure in Results according to the design. See the [survey randomization recipes](https://docs.expectedparrot.com/en/latest/guides/survey_randomization).

For model surveys that branch on answers from shuffled questions, declare the named block with `survey.randomize_question_order("filters", ["natural", "rating"])`, then call `survey.add_block_exit_rule("filters", expression, next_question)`. The expression sees both named answers after either presentation order. Use an ordinary rule on an earlier question to bypass the entire block. Check the join with `ep surveys check-paths` and an `expected_path` such as `[{"any_order":["natural","rating"]},"followup","closing"]`. For actual presentation order, inspect `randomization.exposure_order` alongside the saved answers.

For a web rating scale that should run forward or backward, use `ep surveys set-scale-direction-randomization`. Add `--consistent` to share the direction across questions. For a pair of rows that flip together while other rows shuffle, use `items_to_reverse` and see [matrix rows](references/matrix-rows.md). Its `scale_direction_results.human_results_example` selects the response ID, assigned directions, and displayed options from retrieved Results. Read the entry for the requested question. An assigned direction alone does not establish that the person reached the scale.

When two shuffled choices may have the same label, use fixed answer keys with `--option-label`. Pin and route by key. Follow [Shuffled choice labels](references/shuffled-choice-labels.md) for a runnable example with scenario text, a fixed final option and a check for identical labels.

To extend an existing answer-order experiment, use `ep surveys set-option-randomization pilot.ep --add --question stall --pin-options '{"stall":["No preference"]}' --output updated.ep`. Check both `questions_to_randomize` and `options_to_pin` in the response. Each interview’s recorded options and prompt establish which label an answer code selected.

For [score percentages](references/score-percentages.md), preserve raw points, convert the range, round once and route on the reported value. Check shuffled rows, a half point and an incomplete grid.

For [conditional score replacements](references/score-snapshots.md), keep the original score and the reported value separate. Test skipped questions, skipped writes and the later route after saving.

For [score-based exits](references/score-based-exits.md), compute points from answer labels and test both sides of the cutoff. Check whether an early exit should suppress the survey-wide redirect.

For [randomized picture cards](references/image-cards.md), bind each key to a scenario file in `choice_images`. Test the submitted position with `group_rank_condition(..., rank=1)` when only first place should trigger a follow-up.

For [preassigned ranking cards and write-ins](references/group-rank.md), use `initial_groups` and `write_in_options`. Check the shuffled pool, a changed rank and an unassigned card.

For [a shuffled card sort with a conditional follow-up](references/group-rank.md), use `QuestionGroupRank` and test placement with `group_rank_condition`. Verify that changing rank within a group keeps the same route.

For a follow-up about a [notice repeated in several arms](references/message-exposure.md), give each message a separate name. Test for any `continued` response after all the arms. Exercise each copy and a path without the notice.

To [repeat a shuffled order across pages](references/matched-rows.md), use `follow_order_of` with equal-sized groups of fixed page slots. Share the membership rule when both pages rate the same sample.

To [shuffle boxes inside a moving page](references/numeric-rows.md), group the inputs first, use fixed page slots for the rows and a separate block order for the pages. Reopen both files and check all four paths. A displayed total does not enforce a required sum.

For a [write-in beside a shuffled matrix row](references/matrix-write-ins.md), put a native free-text question after the grid on its page. Map its exact row key in `row_text_questions`. Test changes to the rating and the write-in independently.

To [rate the services a commuter used and ask about the rest](references/selected-matrix-rows.md), filter service keys before shuffling, and skip the grid if the filter is empty. Test none, some and all selected. In a sampled arm keep the screener and both grids under the same guard.
The same guide shows how to filter rows by a submitted matrix cell and test corrections after an edit.

To [randomize ratings for previously named people](references/conditional-matrix-rows.md), filter stable row keys in `question_items`, render names with `item_labels` and skip an empty grid. Test two identical names and one blank entry.

For several questions per row with different answer types, use
`side_by_side` with `randomize_items=true`. The [table example](references/matrix-rows.md)
keeps a radio rating beside a comment and pins the reference row.

For a matrix column count after submission, use `matrix_column_condition` from `edsl.surveys.rules`. For a randomized grid, use `matrix` for one response per row or `checkbox_matrix` for several. The [matrix rows recipe](references/matrix-rows.md) pins one row and verifies the other rows can swap without moving the columns.

To sample one prompt between shuffled ratings, keep the alternatives together at a fixed position. Run `ep skills show edsl-surveys --reference references/page-slots.md` for two builds. Use a single QuestionRandom draw for equal odds or a shared-state reservation to balance exposure across people. Reopen the package and check both choices in both orders.

For repeated prompts in a shuffle, use one answer name per placement. To shuffle only certain positions while keeping instructions or questions fixed, define page groups and use `ep surveys add-question-order-block --fixed-page-slots`. Follow the [fixed page slots recipe](references/page-slots.md) and check all positions after reopening the package.

For a new design, run `ep surveys randomization-guides --brief "DESCRIBE THE DRAW"` before creating a file. Inspect the matched terms. Omit `--brief` to see all examples if no match fits. Choose the closest brief in `data.guides` and run its `show_command`. Identify what moves, which items are eligible, and whether counts must balance across people. Rehearse the saved design and compare the assigned items with those actually shown.

For a saved randomized survey, run `ep surveys show study.ep` and follow the commands in `data.randomization_guides` when present. For a QSF, check the same field in the import response for examples that depend on source metadata. Write down expected paths, assignments and counts from the brief before rehearsing the saved survey.

To balance topics and shuffle every question within the assigned topics, run `ep skills show edsl-shared-state --reference references/balanced-section-shuffles.md`. Put the sample size on the allocator alone.

When a design balances topics across people and samples items uniformly within a topic, run `ep skills show edsl-shared-state --reference references/mixed-nested-draws.md`. Use one allocator and put the block sample size only on the inner draw.

For shuffled rounds from disjoint story pools, use one allocator per pool. See `ep skills show edsl-shared-state --reference references/interleaved-rounds.md`.

For randomization without repeats across rounds from one pool, use one allocator with separate round IDs. The shared history prevents repeats even when some rounds are uniform and others balanced. See `ep skills show edsl-shared-state --reference references/distinct-rounds.md`.

For stratified randomization, balance treatments separately within each group. Put a skip rule on each reservation, carry the selected answer forward and check counts within each group. See `ep skills show edsl-shared-state --reference references/stratified-randomizers.md`.

When a screener limits the choices and each group needs independent counts, guard each group’s reservation and pass it the respondent’s eligible IDs. Check the empty pool, forced choices and counts per group. See `ep skills show edsl-shared-state --reference references/eligible-by-group.md`.

To randomize among eligible blocks after a screener, build the list of eligible alternatives before reserving a place. Skip the draw for an empty list. Run `ep skills show edsl-shared-state --reference references/eligible-randomizers.md` for a working example and check `eligible_question` with `ep surveys show`.

For a [freehand drawing, signature pad or graph](references/drawing.md), use `QuestionDrawing`. Keep the canvas size and background hint in Humanize. Save the stroke coordinates and the geometry the respondent saw.

To mark words or phrases in a passage, use [text highlights](references/text-highlights.md). Give repeated words distinct matrix rows and test clearing a mark.

For [image region validation and routing](references/image-regions.md), keep the coordinates in click order. Validate regions separately from the click count. Test both possible follow-ups after submission.

To [exit a block before a shuffle](references/shuffle-exits.md), guard each follow-up and let the saved order choose the next section.

For a second attempt after a missed quiz question, keep both attempts in the assigned block. Check both answers before showing a correction. See the [fare quiz and four test paths](references/shuffled-follow-ups.md).

For [a passive timer that travels with the draw](references/shuffled-timer-slots.md), keep the marker in the permutation and skip it during display. Save and validate the matching Humanize schema.

To [avoid repeating a prompt across eligible sections](references/first-eligible-section.md), filter planned positions by eligibility and choose the smallest before the shuffle starts. A blank answer must never trigger another copy. Test skipped sections and no selections.

For [a break between two shuffled sections](references/between-blocks.md), compare their one-based positions in `run.block_positions` before either section starts. Verify that the first section shows its break and the second skips it.

For [conditional follow-ups in shuffled blocks](references/shuffled-follow-ups.md), keep each screener and its follow-up in a fixed sequence inside the moving block. Use separate answer keys per visit. Run `ep skills show edsl-surveys --reference references/shuffled-follow-ups.md` to build and test both orders from a brief.

For a quota check that travels with a section, run `ep skills show edsl-shared-state --reference references/moving-quotas.md`. Check both orders after reopening the survey and verify that a skipped question never increments the counter.

To shuffle topics and their ratings while keeping a comment last on each page, follow [fixed section endings](references/fixed-section-endings.md). Check the eight possible plans after saving. For edited QSF layouts inspect `data.recovered_question_orders` before accepting inferred positions.

When everyone gets all sections and all questions in random order, use [nested shuffles](references/nested-shuffles.md). Omit `--sample-size` at both levels. Check that each section stays together and any closing question stays last.

If everyone visits all topics, put `--sample-size` only on the draws inside them. If everyone answers all items in an assigned topic, put it only on the topic draw. The [nested randomizers recipe](references/nested-randomizers.md) checks both variants after reopening the saved surveys.

When a selected group sets a field before its ratings, check `data.arm_writes` and rehearse the [unselected group](references/nested-randomizers.md#check-values-recorded-after-a-nested-draw) too.

For nested randomizers, use `ep surveys set-block-order` once per level. To show two of three blocks, supply all three blocks and add `--sample-size 2` for a uniform draw without replacement. Inspect `data.block_order_parents` in `ep surveys show` to see which block contains each inner draw. For Qualtrics “Evenly Present Elements”, use `ep surveys import-qsf` with `--allocation-scope` for supported block draws. Inspect the allocation rules in `data.allocations` and check actual reservations in Results. Follow the [nested randomizers recipe](references/nested-randomizers.md) to build the survey from a brief and check both paths. For balanced draws from scratch, run `ep skills show edsl-shared-state --reference references/balanced-randomizers.md`.

If every selected section gets its own random subset of questions, give each section a separate inner order. The [nested randomizers recipe](references/nested-randomizers.md) checks all 27 possible sets for two of three topics with two of three items per topic. Reuse both seeds to replay a plan.

For a uniform draw with embedded data, [assign a block and record its code](references/assigned-block-fields.md). Use one decision for the questions and field values. Rehearse each alternative and the case where the draw is skipped.

For [contact list fields](references/contact-inputs.md), build the routing rule with a scenario column. Inspect `data.contact_inputs` when an imported survey reads fields without a Survey Flow declaration.

To [move a hidden code alongside pages](references/shuffled-page-fields.md), give the write a separate block and read it after the shuffle. For independent balanced samples that set flags for later questions, run `ep skills show edsl-shared-state --reference references/independent-samples.md`.

To [count matching ratings after a shuffle](references/numeric-row-counts.md), test each submitted value by name. Compute the count after all rows and put the follow-up on a later page. Try both sides of the threshold and a missing answer.

For [shuffled field assignments](references/field-shuffles.md), use a named draw for the order and keep a separate answer for each version of the field. Run `ep skills show edsl-surveys --reference references/field-shuffles.md` to build a conditional second draw from a brief or audit `data.field_shuffles` after QSF import.

When every respondent should see every block in a random sequence, use one survey. Run `ep surveys set-block-order survey.ep --name sections --blocks '{"A":["a1","a2"],"B":["b1","b2"],"C":["c1"]}'`. List adjacent blocks in authored order. Optionally add `--allowed-orders '[["A","B","C"],["B","C","A"]]'`. To also shuffle pages inside one block, add a second named order whose blocks all sit inside that block. Run with `ep run --local` and inspect `randomization.planned_block_order`, a mapping from order name to blocks shown, alongside named answer columns. Assignment is independent per agent/scenario/iteration and shared across its model variants.

For branching surveys, **before building or editing**, write named cases in `paths.json` from the research brief. Include screen-outs, both sides of each cutoff, each branch and the join. Reopen the saved survey with `ep surveys check-paths survey.ep --cases paths.json`. If it fails on an existing rule, inspect `ep surveys show survey.ep`, then use `ep surveys replace-rule survey.ep --question NAME --expression EXPR --output revised.ep`. This changes the existing rule at its original priority. Rerun the same cases on the file you deliver. See [question path cases](references/question-path-cases.md) for the JSON format.

To recall a ranked favorite, a matrix rating or its code, repeat a write-in or list rows with the same rating, see [answer piping](references/answer-piping.md). Keep the source and follow-up on separate pages. Run the guide in `data.answer_piping_guide` when `ep surveys show` suggests one.

To audit piping, memory or scenario-dependent wording across respondents, run `ep surveys check-prompts survey.ep --cases prompts.json --output report.csv`. Each named case supplies the respondent's full answer history, optional scenario and traits, and question-level text assertions. For a changing sample table, add `--rows visits.csv` and bind case values to columns with `{"$field":"column"}`. See [prompt case examples](references/prompt-cases.md).

To combine existing questionnaires, run `ep surveys compose first.ep second.ep -o combined.ep`. Normal completion continues into the next module. Explicit stop rules end the whole survey. Resolve duplicate question names using `ep surveys rename-question first.ep old new -o revised.ep` before composing. Verify the join and early exits with `ep surveys check-paths`.

To restore selected fields from an approved draft, find the revision with `ep log survey.ep` and read its wording and choices with `ep surveys questions survey.ep --ref COMMIT`. Apply those fields to the current package with `ep surveys update-question`. This also updates the wording stored in its memory plan.

Use `ep surveys update-question survey.ep debrief --interview-guide-file moderator.md --max-turns 3 --output review.ep` to install an approved interviewer guide and keep the original instrument. The same two options work on `create` and `add-question`. Read back the saved `interview_guide`, `max_turns`, and participant-facing `question_text` with `ep surveys questions review.ep`.

To change an existing question's type, use `ep surveys replace-question intake.ep rating --question-json '{"type":"linear_scale","options":[1,2,3,4,5]}'`. This keeps its name, position, routes and memory. The replacement inherits wording if omitted. Supply all settings for the new type, such as `interview_guide` for an AI interview. For browser follow-ups, pipe the earlier answer into that guide. Read back the saved survey and exercise each language and path.

For a survey with multiple versions, use `ep jobs variants` to find a representative interview index for each assignment group. On each version check a valid boundary with `ep jobs test-case --expect` and an invalid one with `--expect-rejection QUESTION`. For count-only questions use `ep jobs preview-prompt --expect-comments false` and inspect the rendered wording.

To use a supplied panel of test readers, run `ep run study.ep --models readers.ep --local --output rehearsal.ep`. Each reader keeps its own settings and replies.

For an offline regression test that supplies the same new replies to each assignment, run `ep jobs test-case study.ep --interview-index 0 --responses replies.json --expect answers.json -o checked.ep`. For a full rehearsal, use `ep jobs test-case study.ep --all -n 4 --responses replies.json -o rehearsal.ep` to run four iterations per assignment and save their prompts, raw test replies and decoded answers. For a saved treatment schedule, omit `-n` to use its planned iterations. `ep run --local` runs on this machine and still calls the provider for a hosted model. Both JSON objects map question names to values. Write each expected answer from the research brief before running the case. A budget reply can name the options directly, e.g. `{"bus":75,"rail":25}`. The corresponding final answer to check in `--expect` is `[{"bus":75},{"rail":25}]`. The command exercises the actual interview, returns a nonzero exit for a mismatch or validation error, and saves the completed case as Results on success.

For a constant-sum matrix, use [one budget per required total](references/matrix-budgets.md). Check that a surplus in one row cannot make up for a shortfall in another. Inspect `data.budget_cells` after QSF import to recover both source IDs.

For a ratings grid based on an earlier checkbox named `used`, create a matrix with
`--param 'question_items={{ used.answer }}'` and repeat `--option` for the rating scale.
This supplies the complete row list for each respondent. Use repeated `--question-item`
for individually specified rows. Test with someone who picked two services and check
that they can give each service a different rating. A `NESTED_MATRIX_ROWS` warning
includes a JSON patch for `ep surveys update-question`.

To rename a fixed text choice, use `ep surveys rename-option pickup.ep method "Counter" "Staffed desk" -o revised.ep`. This updates its slot, its pin, direct routing comparisons, and simple Jinja wording comparisons. The receipt lists the wording fields changed. Inspect `data.option_rename` and use `ep surveys check-paths` to rehearse the routes. For a `REVIEW_OPTION_WORDING` warning, inspect `wording_to_review` and update the comparison in each affected field. Keep its respondent-facing text intact, then check each branch with `ep surveys check-wording revised.ep --answers '{"method":"Staffed desk"}' --expect followup "Did the Counter 4 sign match your ticket?"`. Use the question names and approved wording from the actual survey.

For local edits, start with `ep surveys questions survey.ep`. Change wording or choices with `ep surveys update-question survey.ep NAME --question-text "..."` or repeated `--option` flags (the full ordered list). Use `--patch` for other fields, and `rename-question` for names used in piping, memory, or rules. Add `--output revised.ep` to keep the source. Use `ep surveys set-groups` to replace page boundaries, `ep humanize schema create --base-schema existing.json` to preserve browser settings, and `ep surveys check-paths survey.ep --schema humanize.json --routes routes.json --page-csv screens.csv` to trace the visible pages for named sets of sample answers, including fixed outcomes for staff-only routing questions.

For a fixed allocation such as 60 points across three programs, use `budget` with `budget_sum=60`. Check a valid split such as 0/20/40 and a split totaling 59. Use `distribution` for probability shares and `demand` for quantities at specified prices. Get the installed example with `ep schema show --question_type budget`.

To choose a question type, use `ep schema list` for the installed catalog or
`ep schema list --search prices` to match a word in its descriptions. Use
`ep schema show --question-type demand` for a real serialized example.

To test an instrument's saved answer constraints without running a job, use
`ep surveys check-answers survey.ep --cases checks.json`. Supply a JSON array
of cases such as `{"case_id":"zero","question":"quantity","answer":0,"expected":"accept"}`.
Rejected values, normalized answers and expectation mismatches appear in the JSON receipt.
Use `--output audit.csv` to save all decisions, including mismatches. Repeat
`--column` to choose the report fields and their order.

For checkbox limits, test an empty selection, a valid boundary, and one over the
maximum. Each check reports the submitted `selection_count`. If an out-of-range
answer is accepted because `permissive` is true, the observation explains why.
For a hard limit, change that question's `permissive` setting to false and
repeat the checks against the saved survey.

For an integration or codebook, `ep surveys response-schema survey.ep QUESTION...` shows the saved response records, including nested fields and option values. Use `--output contracts.json` for a mapping of question names to independent JSON Schemas. For choices piped from a scenario or earlier answer, pass `--displayed-options menus.json` to either command. Key the JSON by question name and supply each interview's actual ordered options, for example `{"repair":["07","007"],"faults":["Hinge","Bell"]}`. Export once per distinct menu. Keep the generated raw answer records and the saved question's code/label settings. Cross-field rules such as ordered endpoints and allocation totals can require `check-answers`.

Choose the grid type by the answer you need for **each row**. For one rating per row,
use `matrix`. Its rows can come from an earlier checkbox through
`--param 'question_items={{ used.answer }}'`. For several selections per fixed
row, use `checkbox_matrix`. Compare the related types with
`ep schema show --question-type checkbox_matrix`.

To offer only the respondent's selected choices in a follow-up, pass the earlier checkbox answer as the entire `question_options` string. This example asks for two priorities, then one favorite.

```bash
ep surveys create --question-type checkbox --question-name priorities --question-text "Which two matter most?" --option Lighting --option Signage --option Cleanliness --min-selections 2 --max-selections 2 --output priorities.ep
ep surveys add-question priorities.ep --question-type multiple_choice --question-name favorite --question-text "Which is your favorite?" --question-json '{"question_options":"{{ priorities.answer }}"}'
```

Reopen the survey and render the follow-up with two known selections. Lighting and Signage should be the only available choices.

```bash
python -c "from edsl import Survey; q = Survey.git.load('priorities.ep', sync_coop=False).get('favorite'); selected = ['Lighting', 'Signage']; assert q.render({'priorities': {'answer': selected}}).question_options == selected"
```

To retire a question, use `ep surveys drop-question source.ep --question entrance --output revised.ep`. Remaining questions keep their section membership. The editor updates sampling and shuffle settings and preserves the requested draw size. If the remaining pool is too small, or a surviving rule reads the removed answer, the edit returns a validation error and preserves the source and any existing output. Read the affected rule expressions or the remaining pool and draw counts before revising the design.

To swap or harmonize question identifiers, use one mapping of original to final
names: `ep surveys rename-questions pilot.ep --rename homeward outbound --rename outbound homeward -o field.ep`.
This keeps the original question order and updates routing, answer piping and
memory references together. Check distinct answer paths with `ep surveys check-paths`.
Use `ep surveys rename-question pilot.ep old new` for a single field rename.

To move a question in a saved survey, use its neighbor's name. For example, `ep surveys move-question source.ep --question entrance --before closing --output revised.ep` keeps the source and writes the new order, routing, and memory to the output. Use `--after` for the other side of a neighbor or `--index` for a zero-based position.

For simulated surveys that quote a previous free-text answer exactly, use `{{ reported.answer | verbatim }}` in the follow-up. This keeps literal placeholders, template-like text and unfinished braces in pasted email subjects, receipts or code. Put `verbatim` last when displaying a transformed value. Check both the recorded user prompt and question text with a sample that actually contains braces.

For a checkbox with hard selection limits, set `min_selections` and
`max_selections` and keep `permissive` false. Set `permissive` true for
advisory counts. The checkbox still requires choices from its option list.
Read each question’s `permissive` flag alongside its bounds in `ep surveys questions survey.ep`. Verify the saved survey with empty, in-range, and over-limit examples.

To present a saved survey in a terminal, run `ep surveys show survey.ep --markdown`. Add `--with-question-names` or `--with-question-types` to label the headings. Add `--expand-options` to list every dropdown choice. On success, stdout is Markdown you can include directly in your reply. Use `ep surveys show survey.ep` for the JSON summary. Its `item_order` interleaves named instructions and questions in authored order. Read scale-point text from each question’s `option_labels` and matrix rows from `question_items`.

For a translation or copy-editing worksheet, run `ep surveys export-wording survey.ep --source-heading English --translation-heading Spanish --output wording.csv`. The CSV preserves authored text, placeholders and line breaks. Its Code column identifies scale anchors. For piped choices or matrix rows, the worksheet includes the source template and any saved text additions. Check the warnings for values supplied only at runtime. This exports the survey definition; deployment-specific messages and runtime substitutions are separate.

For a vendor's Word proof, use `ep validate --file proof.docx` to check the
visible programming specification before saving it with `ep surveys import-docx`.
Check the reconstructed routes against the researcher's intended paths. If the
source is an ordinary Word questionnaire, use the paragraph preview and original
document to build questions and rules with `ep surveys`.

For branching, the last matching rule added to the same question and phase wins. Make a fallback exclude cases already routed elsewhere. Reopen the saved survey and execute each respondent path with `Survey.next_question`, including declined consent, fractional scores just beyond each tier’s cutoff, and the join. See [checking survey routes](references/checking-survey-routes.md). For repeated-measures designs, verify period balance, ordered transitions and the rendered question order together using the [counterbalancing example](references/counterbalancing.md).

For a Qualtrics import, choose the [workflow for a survey URL or an offline QSF export](references/qualtrics-migration.md). Check `pre_draw_inputs` for fields read before randomization and `inactive_regions` for surplus map tests. For a deleted scale with no rows or no answer columns, check `archived_questions.scale_templates` and supply explicit IDs and labels before reuse.

For detailed API behavior, use [survey reference](references/survey-reference.md), [full reference](references/full-reference.md), [composition contracts](references/composition-contracts.md), and [probabilistic responses](references/probabilistic-responses.md).

Related EDSL guidance: `edsl:edsl-quirks` and `edsl:edsl-study-files`.

Optional EP Agent cross-references may appear as `ep-agent:<skill-name>`. They describe research workflows or platform processes and are not part of the EDSL API.

For simulated respondents who need guidance at specific questions, use `ep surveys add-instruction menu.ep --name budget --text reminder.txt --for-question price_first --for-question price_revised --output pilot.ep`. Repeat `--for-question` for every intended question. This leaves approved question wording intact. Check the reported `instruction_questions`, then reopen the package with `ep surveys check-prompts` to verify the cue's presence at the targeted questions and absence at blind controls. Specify earlier answers in the cases when testing memory.

To change a reminder already present in `ep surveys show`, use its instruction name:
`ep surveys update-instruction fleet.ep period --text weekly.txt --for-question miles --for-question fuel -o weekly.ep`.
Repeating `--for-question` sets its complete new scope. Omit it for a wording-only edit that retains every placement. Inspect `instruction_questions` and verify rendered prompts when placement matters.

When field notes identify an older draft by wording or ordered choices, use `ep surveys find-revisions pilot.ep --question '{"question_text":"Why?"}' --output appendix.ep`. Include all known fields for one question in the same JSON object. Repeat `--question` for another question. Check `match_count` and cite the original commit. Only a unique match can be exported.

When someone supplies sample answers and asks what changed for those respondents, use `ep surveys diff survey.ep --routes answers.json`. The file maps respondent names to answer dictionaries. Read each route’s before and after question names. Add `--route-csv paths.csv` for a spreadsheet handoff. Use `--route-headers applicant previous current` when the recipient specifies those column names. For one version use `ep surveys check-paths survey.ep --routes answers.json`.

For a review of the last survey save, run `ep surveys diff SURVEY.ep`. To compare two supplied versions, use `ep surveys diff approved.ep revision.ep`. For several incoming copies, run `ep surveys diff approved.ep north.ep east.ep west.ep`. For a reviewer checking reminders, `ep surveys diff approved.ep revised.ep --instruction-csv changes.csv` lists each question where a named reminder was added, removed or reworded. Use `--instructions` for JSON.
In each comparison, `before` is the master and `after` is the named copy.
Read `removed_fields` as fields the named copy has already removed. To undo
an unauthorized removal, restore the value in `fields.FIELD.before`. An empty change
list means the copy also lacks any *required* revision that was absent in the master.
For a release that requires changing *only* specified question fields, add
`--expect-field QUESTION FIELD` for each required edit. For example,
`ep surveys diff master.ep canal.ep ridge.ep --expect-field sessions permissive`
checks both releases. A mismatch exits 5 and returns every comparison in
`error.details[0]`. Read each `field_check` for missing or unexpected changes,
then inspect the values to confirm that the edit did what the researcher authorized.
Check the assignment settings as well as the changed questions before describing what a participant would experience.

After editing response choices, check `warnings` in `ep surveys show SURVEY.ep` or `ep validate --file SURVEY.ep`. Read `data.routing_label_check` to see how many fixed-choice labels were checked and which comparisons use a free-text answer. A routing label warning identifies a comparison against a choice the respondent can no longer select. To hand off the findings as a CSV, use `ep validate --file SURVEY.ep --warnings-csv review.csv` and check the returned count and path. Select just the requested fields with repeated `--warning-column`. Check the affected paths after changing the rule.

Before fielding a survey with shuffled options, run `ep validate --file SURVEY.ep`. Check its warnings for stale pins and shuffles that cannot vary. For each question in `data.option_order_check.requires_interview_data`, verify the expected option order with representative inputs.
