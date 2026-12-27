# Qualtrics survey migration and QSF import

## When you have a working test URL

Read the migration package's workflow with `ep skills guide Zugunruhe`. After installation, start a capture with `zugunruhe inspect '<test-url>' --output captures/pilot`, then use `zugunruhe next -C captures/pilot` to inspect the recommended next step. Use a disposable test link because navigating a hosted survey can record responses. Check the capture's traversal status and review inferred branches against the original questionnaire.

## When you have an exported .qsf file

Work from the local JSON export. Zugunruhe's browser capture requires a working URL. A QSF contains the survey specification and can be read even after the original site closes.

To reverse whole categories, construct a `QuestionCheckBox` with
`option_groups` mapping each answer key to its heading. Keep groups
contiguous. Set the selection limits once across the question. Apply
`ep surveys set-scale-direction-randomization survey.ep --question products --consistent`
and repeat `--question` for each linked list. Inspect
`data.choice_group_reversals` after import. Reverse the heading sequence
and verify that choices within each heading stay in source order.

For a summary of a submitted budget, match the source choice IDs before
calculating amounts. Test a zero, a fractional share and a missing
answer. A blank row must never shift the following amounts up a row.
For a comparison table, put a Markdown table in a `SurveyMessage` after
the budget page. Use `{{ share.answer | budget_amount('schools', 1) }}`
for the second fixed option when its key is `schools`. Check each cell in
`data.budget_recaps`, including branches with a different budget order
and paths that skip the comparison. For `data.archived_budget_recaps`,
supply the original source IDs as scenario fields with keyed allocations.
Check the active question text if an older editor copy names other inputs.

When a task follows the single option a participant saw, save the
allocator's source ID at page entry. Use the ID for both the label and
the follow-up skip rules. For imports, inspect `data.displayed_choice_loops`.
Compare each `draw` with the source question's assignment. Replay with
a blank response, resume the timed page and verify one matching row.
For a selected-choice loop, use the participant's submitted answer.

For a follow-up asking for details on selected rows, put a page break
between the matrix and a `QuestionSideBySide`. For a required contact
and note, use one `kind="text"` column with `required=True` and two
named fields. For validated numbers use `kind="number"`. Confirm
`data.cell_followups[].entry_kind` against the source validation. Give
each row a stable key and use `item_labels` for its wording. Keep the
source page before the follow-up even if both sections shuffle. Install
a skip rule for an empty table unless some rows always appear. On QSF
imports, check `data.cell_followups` against the source row and answer
IDs. Resume with no selections, a subset and all rows. Verify that edits
remove obsolete rows and that hidden rows cannot be submitted.

When a balanced assignment has several copies of a follow-up, give each
copy a unique name and gate it on its own arm and submitted decision.
For imports, inspect `data.branch_followups`. Check `source_question`
against `sources[value]` and test each choice in every arm. For a shared
browser observation, confirm every closing page has its own `end_flow_id`
and the same export columns. Resume before submitting each exit.

For a human verification step, attach
`{"human_verification": "turnstile"}` to the message in the Humanize
schema's `questions` mapping and use a configured Coopr deployment.
A QSF with a live CAPTCHA stops CLI export with
`QSF_HUMAN_VERIFICATION_REQUIRED`. Read the saved JSON report. For V1,
compare the original and replacement text in `verification_prompt`.
Check that only the intended messages require verification. Keep the
survey and complete schema together. Test a missing token and a valid
submission on the protected page before fielding.

When each section needs its own random integer, put a `QuestionRandom`
and the `QuestionCompute` that maps it to the desired range at the start
of that section. Include both names in the same block order as its
prompts. Test two different section orders and a resume. A later section
must keep its own draw. For QSF imports, compare `data.grouped_integers`
with the corresponding `block_order` assignment and check whether the
source requested a text or numeric result.

For display rules in shuffled blocks, inspect `data.rules` from
`ep surveys show study.ep`. A name in `prior_answers` contributes its
choice only if that block has already appeared. The importer supports
positive selections on an earlier written radio question in a complete
shuffle of fixed blocks. Check both orders, including any alternatives
in the current block. Keep the original question IDs even when two
prompts have the same label.

Check `data.repeated_choice_ids` by question ID. A fixed radio order can
repeat a single response ID in adjacent positions. Compare `source_order`
with `choice_ids`, match `recode_values` to the codebook, and submit each
option once. Preserve gaps in the response codes. A deleted question can
share its export tag with a live replacement.

If `data.choice_layouts` has a null randomization, request the original
choice or row policy. A neighboring question with the same labels can
have a different order. Copy only confirmed entries, keeping the ordered
choice IDs, into a JSON file such as
`{"QID8":{"choice_ids":["3","5","9"],"randomization":{"Type":"All"}}}`.
Run `ep surveys import-qsf study.qsf -o restored.ep --choice-layouts orders.json`.
Use `None` for a confirmed fixed order or the full advanced policy for
pinned, hidden or sampled options. Check multiple sessions, repeat visits,
answer codes and any enclosing block draw. Use the native option or row
shuffle for new designs. Never treat a test layout as recovered evidence.

When a block shuffles entire questions, inspect `data.order_evidence` for
`repeated_matrices` or `numbered_scale`. Check the witness IDs in the
original QSF. Compare the prompts and response positions across all copies,
including any reverse-scored items. Verify the suggested fixed policy in
`data.proposed_choice_layouts` with the study author before applying it.
After import, check that question order still varies while the confirmed
rows or response labels stay fixed.

When an advanced choice layout is missing, inspect `data.order_evidence`
and `data.proposed_choice_layouts` in the `ep surveys import-qsf` report.
Two patterns can suggest a full shuffle.

- `parallel_shuffled_grids` compares the same sequence of at least two
  distinct rating grids in three or more live blocks. Check the matching
  row and scale IDs in `witnesses`, then check `shuffled_controls` for the
  other grids. Confirm whether each grid should draw independently.
- `graded_text_choices` compares text answers in a graded quiz with at
  least four shuffled peers and three fixed sets of increasing numbers.
  Check `witnesses` and `fixed_controls` for a pinned option or another
  exception to that pattern.

For legacy single-answer Likert grids, inspect
`data.inferred_matrix_orders` for `kind="legacy_listed_order"`. The draft
keeps the exported row sequence and preserves a separate explicit shuffle.
The source still has an empty advanced layout in `data.choice_layouts`.
A null layout alone cannot establish the intended order.

The importer checks for older grids without ID counters, visibility or
balancing fields. It requires a separate shuffled scale on the next page
or a scale split across pages with continuous row export tags and a
shuffled comparison block. Check `scale_pages`, `controls` and each
`choice_ids` list. Compare the draft with a fielded survey or use
`--order-evidence` to review a matching release. Strict mode requires
confirmation. Copy only `choice_ids` and the approved `randomization`
under each question ID into the JSON file for `--choice-layouts`.
For a new design, use `QuestionMatrix` with `randomize_items=False` on
fixed pages and `randomize_items=True` on the shuffled comparison.
Keep the response scale in its original order.

For a single-column checkbox grid, `pinned_write_in` suggests shuffling
the regular rows and keeping the final write-in last. Check that at least
two other advanced grids with the same column and write-in labels pin
that row. Review any `fixed_controls` separately.

The importer can draft that shuffle when the grids lead consecutive
blocks, share a column limit and have an explicit fixed comparison
outside the run of advanced grids. Check `data.inferred_matrix_orders`
for the witnesses, fixed controls, limit and proposed row IDs. The
receipt keeps the missing source layout in `data.choice_layouts`.
Check that the text field moves with the right label and that the
selection limit still applies. Strict mode requires confirmation.
For an approved draft copy only `choice_ids` and `randomization` under
the question ID into the JSON file for `--choice-layouts`. Otherwise
supply the corrected layout. With weaker evidence the suggestion in
`data.proposed_choice_layouts` leaves the rows unchanged.

For a new design, use `QuestionCheckboxMatrix` with `randomize_items=True`
and `items_to_pin=[items[-1]]`, where `items` lists the row keys and the
last key identifies the write-in row. Configure the text input separately
with Humanize `row_text_questions`.

Entries in `proposed_choice_layouts` retain the diagnostic. Pass only
confirmed entries to `--choice-layouts`. Test that rows or choices move
as intended, scale points and fixed controls stay in order, and reloading
the attempt restores the same draw.

For shuffled picture cards, check the original choice IDs as well as the
pictures. Two cards can use the same file. Select both, save and reload, then
check that each ID has its own rank. In a Coopr backend test, pass a fresh
`random.Random(seed)` to `draw_randomization` for each repeat. Keep the
question plan and any earlier answers fixed while comparing the draws.

For a missing two-item layout, review a local UTF-8 CSV with one header
row and one rank column per ID, such as `bid_DO_3` and `bid_DO_5`. Use the
same study and survey version. Remove metadata rows and unrelated columns.
Retain another two-item question with a known full shuffle as a comparison.

```sh
ep surveys import-qsf study.qsf -o review.ep --order-evidence ranks.csv
```

Inspect `data.order_evidence` for counts in declared order, reversed order
and blank pairs. The importer requires a unique export tag, both ranks
exactly once or both blank, and no balancing or reversal settings. It proposes
a full shuffle in `data.proposed_choice_layouts` only when at least 30 paired
observations show all four combinations with a known shuffle. That threshold
is a review heuristic. Observations alone cannot prove the original sampling
probabilities. By default the draft keeps the unresolved layout. Confirm the design,
save only confirmed entries to `orders.json` and reimport with
`--choice-layouts orders.json`. In Python use `import_qsf(data,
order_evidence="ranks.csv")` to get the same two report fields. Individual
responses are never included in the report.

**Check the required answer independently of order.** For a required
radio question with one active local `Selected` test, inspect
`data.required_radio_answers` for the question name, choice ID and label.
Keep the receipt private because it includes answer keys. Humanize uses
`custom_validation.select_exact_answer` with the label. Coopr checks the
label after shuffling. Recodes remain available for analysis. The importer
uses standard feedback. Review optional questions, compound conditions,
dynamic options, samples and repeated labels separately.

For a new human survey, add an entry like this under `questions` in the
Humanize schema. Use the exact label from the multiple-choice question.

```json
{"fruit_check": {"custom_validation": {"select_exact_answer": "Apple"}}}
```

In a balanced draw, repeated comprehension checks can lose their
advanced layouts. Inspect `data.inferred_option_orders` for two drafts.

- `joint_page` keeps the first check in listed order when both checks
  also occur as standalone shuffled lists and the second always explicitly
  shuffles in the combined scenarios.
- `separate_pages` shuffles the matching first check on each branch like
  the following check on its own page.

These are inferences. Confirm the layout with the author or recorded
orders. Strict mode rejects an unconfirmed draft. Keep the original
`choice_ids` with the approved `randomization` under each question ID
and pass that mapping with `--choice-layouts`. Test a correct choice,
a wrong choice and a blank on each path after refreshing.

**Check answer order and scoring separately.** A shuffled question block
can contain both fixed and shuffled options. Inspect
`data.inferred_option_orders` and the `QSF_INFERRED_OPTION_ORDER` warning.
For a quiz with the same one-point rubric throughout, a draft can shuffle
text answers if at least four text peers shuffle, their correct keys cover
every position and at least three increasing numeric sets stay fixed.
For a numbered scale, a draft can keep the same visible scale fixed when
the intact items agree and include at least two forward and two reverse
keys. Both rules require one shuffled pool. Only the quiz text items
use `questions_to_randomize` for answer order.

These are estimates. The source layout stays null in `choice_layouts`.
Review the witnesses and controls. To confirm or change the draft, copy
only `choice_ids` and `randomization` under each QID into a JSON file
and pass it with `--choice-layouts`. Strict mode rejects unconfirmed
drafts. Supplying `--order-evidence` disables automatic inference.

Keep the local `.qsf-report.json` private. Its `choice_scoring` field
can reveal answer keys. For static single-choice items with unique plain
labels and explicit recodes or one graded key, use
`report.encode_scored_choices({"item": "Red"})` on saved answer labels.
Each entry gives the original choice ID, recode (defaults to that ID)
and category grades, even if the display position changed. A supplied
null stays null. Unknown labels raise an error. Unmapped questions are
omitted. The lookup leaves categories separate and adds no score to
the survey or Humanize schema.

**Review shuffled scales with a missing matrix layout.** Suppose
a flow randomizer permutes three or more blocks. All but one start with
instructions and shuffle every rating question on one page. The last
scale uses a single matrix with an empty advanced row layout. Check
`data.inferred_scale_shuffles` for the flow, matrix block, sibling item
pools and draft order. The importer uses the native question plan to
shuffle each set of statements and `randomize_items=True` for the matrix.
Answer columns stay fixed. A saved `ConsistentScaleReversal` flag is
retained in the record. It does not identify any reversing slots.

The `QSF_INFERRED_SCALE_SHUFFLE` warning means that only the sibling
scales specify their item order. A full shuffle, a forward or reverse
draw, pinned rows and a subset can yield different experiments. Strict
mode requires review. Supply `--order-evidence` to inspect records without
applying this draft. To confirm or override it, pass `--choice-layouts`
with just `choice_ids` and `randomization` under the grid QID, preserving
the original consistency flag. For a new design, choose the row policy
explicitly and test it independently of the block and question shuffles.

**Check repeated matrices inside one flow draw.** The order of blocks,
the order of whole grids inside a block and the order of rows inside a grid
are separate decisions. Inspect `data.inferred_matrix_orders` first. The
draft can infer a missing row policy when parallel blocks in one randomizer
match in structure and the intact grids agree. Only aligned questions at the
same position may be missing a policy. A missing entry cannot be a witness.

- For fixed rows, at least three matching copies of the grid occur in
  matching pools of shuffled questions. The draft keeps the row IDs in
  source order while the surrounding questions move.
- For shuffled rows, at least three blocks share a sequence of rating
  grids. A single intact copy requires at least two more shuffled grids
  in every block. For a new survey, set `randomize_items=True` on each
  `QuestionMatrix` to give it an independent shuffle.

Inspect `flow_id`, `block_ids`, `witnesses` and `controls` before launch.
The CLI warns with `QSF_INFERRED_MATRIX_ORDER`. Strict mode requires
confirmation. Check for hidden rows, pinned items or a shared permutation.
Only copy `choice_ids` and the verified `randomization` under each source
ID into `--choice-layouts`. The original entry in `data.choice_layouts`
stays null until confirmed. Supplying `--order-evidence` disables inference.
Weaker matches remain in `data.proposed_choice_layouts` for manual review.

**Check two-row sliders in balanced variants.** With `--allocation-scope`,
inspect `data.inferred_slider_shuffles`. A balanced draw may choose one of at
least three parallel blocks, even within a larger randomizer. If the blocks
start with two comparable slider rows and end with a separately shuffled
binary choice, EDSL checks the other arms of that draw. The draft shuffles
both rows when every sibling explicitly shuffles them and exactly one
advanced layout is missing. An absent randomization setting stays fixed.

EDSL uses a question order plan to move the numerical questions together
on one page, retaining each row's own label, starting value and answer key.
The follow-up uses its own option draw. Check both orders before launch.
The CLI warns with `QSF_INFERRED_SLIDER_SHUFFLE` and strict mode stops.
Inspect `flow_id` and `witnesses`. To confirm, copy only `choice_ids` and
`randomization` under the source question ID into `--choice-layouts`.
Use `{"Type":"None"}` if the rows were fixed. Supplying `--order-evidence`
instead disables automatic inference and returns proposals for review.

**Check picture card order separately from assignment.** With
`--allocation-scope` and the required `--graphic` inputs, inspect
`data.inferred_card_shuffles` for a draft full shuffle. This applies when a
balanced draw selects one of at least three parallel, single-question blocks.
Each uses one group of image cards with an exact pick count. Exactly one
layout is missing and every other arm explicitly shuffles all its cards.
EDSL uses `questions_to_randomize` for the cards. The balanced draw still
selects the block independently.

Check the listed witness questions and confirm that every position could move.
`data.choice_layouts` retains the missing policy as null. The CLI warns with
`QSF_INFERRED_CARD_SHUFFLE` and `--strict` stops on the inference. To confirm,
pass `--choice-layouts` a JSON object keyed by question ID. Copy only
`choice_ids` and `randomization` from each confirmed entry. Use
`{"Type":"None"}` for a verified fixed order. Recorded group and rank cells
describe the response and cannot establish initial positions.

**Draft from recorded orders in one import.** Use a local export from
the same survey version. `--order-evidence` alone reviews it. To build
a draft directly from recorded orders, add `--apply-order-evidence`.

```sh
ep surveys import-qsf study.qsf -o draft.ep --order-evidence orders.csv --apply-order-evidence
```

In Python use `import_qsf(data, order_evidence="orders.csv", apply_order_evidence=True)`
or the same arguments on `Survey.from_qsf`. The report records aggregate
counts under `order_evidence` and the decisions under `applied_order_evidence`.
Each original missing layout remains null in `choice_layouts`. No individual
response or order history is added to the package.

Every missing layout must qualify in that file. The importer stops if any
lack support. Two-item ranks can support a shuffle. Complete CSV sequences
or SPSS parts can support a fixed order. Counts of answered matrix rows
alone cannot establish order. This option never applies QSF-only suggestions.

`QSF_APPLIED_ORDER_EVIDENCE` flags a draft. Observed sequences cannot
prove the intended settings or probabilities. Strict mode requires review.
After author confirmation, save the approved entries from
`data.applied_order_evidence` and replace `--apply-order-evidence` with
`--choice-layouts orders.json`. Keep `--order-evidence` to check fixed
decisions against the records. Do not combine both application options.

**Review recorded choice or matrix row orders.** When the QSF omits an
advanced layout, use the original export from the same version. Keep one
order format per file and include a question with a known full shuffle.

```sh
ep surveys import-qsf study.qsf -o review.ep --order-evidence orders.csv
```

For a UTF-8 CSV keep the three Qualtrics header rows. A column such as
`trust_DO` must have the matching question ID in its metadata, for example
`{"ImportId":"QID7_DO"}`. Each nonblank cell must list every choice ID once,
as in `9|3|5`. For a legacy SPSS export install `pyreadstat` and pass
`--order-evidence study.sav`. EDSL reads order columns such as
`DO_Q_trustPt1` and `DO_Q_trustPt2`.

Inspect `data.order_evidence[QID].parts`. A fixed order proposal requires
at least 30 observations, all in the declared order, and variation in a
known shuffle. CSV comparisons require 30 shared records. SPSS comparisons
require matching consecutive parts starting at one, at least two, with 30 or
more observations for both questions. Check `comparison.joint_observations`.
Zero means the comparison checks the export across separate groups.
The report retains aggregate counts and question IDs.

An unobserved alternative order is still possible. Confirm the layout
before copying entries from `data.proposed_choice_layouts` to a JSON file.
Pass it with `--choice-layouts orders.json` and keep the evidence option
to check for recorded orders that contradict a fixed decision.

For a single-answer Likert or bipolar matrix missing its advanced row
layout, run `ep surveys import-qsf study.qsf -o review.ep --order-evidence responses.csv`.
Use the same survey version. Keep the three original Qualtrics header rows
and the matrix columns with numeric answer IDs. Omit rank columns and
unrelated data. EDSL checks export tags, question and row text, and
`ImportId` values. Custom recodes and dynamic rows are unsupported.

Inspect `data.order_evidence[QID]` for complete, partial and blank counts.
If `max_answered_together` equals 16, a design showing only 15 rows could
not have collected those answers. Smaller counts can reflect skipped rows.
With `--choice-layouts`, the check rejects a hidden row that was answered
or a subset too small for the observed answers. The report keeps aggregate
counts only. `order_observed` stays false. Verify the shuffle, pins and
reversal in the editor before applying any policy.

Before using a screening rule, inspect `data.inactive_branch_sources`
for `deleted_radio`, `missing_entry` and `missing_numeric_entry`. For a
numeric attention check, verify the required value and any conditional
write. An absent answer cannot match a positive integer. Confirm the absent question was
intentionally removed. Rehearse each remaining OR condition. For
`data.renumbered_radios`, compare the inferred option with the original
editor label and test one accepted and one rejected answer. Inspect
`data.completion_quotas[].display_only_selections` for counters referring
to static text. Confirm which real answer should count with the author.
For a new design, put a required radio question before the exit, explicitly
choose whether exclusions count and run an eligible respondent again
after the limit is met.

For a bounded retry, use separate question names per attempt. Check the
prior attempt was reached and its follow-up was visible before reading
its selection. Repeat the same test on each successive branch. Rehearse
a skipped arm, a first success, a retry with a changed choice and the
final attempt. For image-only radio choices, supply original graphics,
match `data.choice_keys` to the submitted key and check the following
prompt shows only that attempt’s pictures, in order. Also test a blank.

For a deleted Hot Spot or group ranking, inspect
`data.interaction_restoration` after `--include-archived-questions`.
Use the named helper from `edsl.interop.qsf` with a definition from
`report.archived_questions.interaction_templates`. Pass an ordered item
ID to label mapping to `restore_group_rank`. For `restore_hot_spot`, pass
`graphic_id`, an image FileStore as `image`, coordinate `width` and `height`,
and `regions` mapping each ID to a pair of label and pixel vertices.
Keep the returned ScenarioList with the rating question. Rehearse both
group orders or rate different regions independently. Reconstruct historical
targets only from supplied records. Keep these examples out of the live survey.

For a brief that reuses an old scale, run `ep surveys import-qsf` with
`--include-archived-questions`. A deleted horizontal slider, Likert grid or bipolar grid
with no rows can appear in `archived_questions.scale_templates` in the JSON
report. Read the requested question ID and supply distinct plain row labels
in order. For example, import `restore_scale_rows` from `edsl.interop.qsf`
and call `restore_scale_rows(template, {"7": "Clarity", "2": "Accuracy"})`.
Check the returned survey and Humanize settings separately. Match the
slider thumb position to each ID, including after swapping rows. Historical
labels require source evidence. Never add the test rows to the live import.

For a deleted Likert grid with a shuffle, inspect `data.shuffled_scale_rows`.
Bind every saved `row_ids` entry exactly once. If the list is empty, use
the row IDs from the brief. Never create rows from surplus slots or
`unbound_export_tags`. When `column_order_required` is true, pass the
confirmed `column_order` to `restore_scale_rows`. Use `"fixed"`, `"shuffle"`
or `"random_direction"`. Otherwise omit it. Reopen the same attempt and
check the positions and answer keys. Try new attempts to check the draw.
Keep the original template and any unknown historical layout unchanged.

For a public code that follows a respondent across pages, create
`QuestionRandom(question_name="receipt", result_type="response_id")`
before the first page. Pipe `{{ receipt.answer }}` into each message.
After `ep surveys import-qsf`, use `data.response_ids[].question` to find
the corresponding answer column. Reload a page, then start a separate
response. Check that only the new response gets a different code.
Review `external_source_ids` with the study owner before sharing a code
with a third party. Keep authentication and payment verification separate.

For a TurkPrime completion code, compare `data.completion_code_providers`
with the active question text. Preserve the instructions and the provider
on the same message. Skip it on refusal. Never copy a code from an editor
draft. Check delivery in a provider session before using the imported survey.

For a rating after a required drag ranking, inspect `data.rank_thresholds`.
A cutoff of 2 takes positions 3 and later in the submitted ranking.
Check the same labels after reversing the order and reloading a saved draw.
If `data.rank_threshold_restoration` lists a deleted pair, obtain the
original cutoff before calling `restore_rank_threshold(template, threshold=n)`
on `report.archived_questions.rank_threshold_templates[qid]`. A blank
value is unknown. Keep this pair outside the live survey.

Inspect `data.rank_extremes` after a checkbox and a page of numeric ranks.
EDSL offers all selected items tied for the highest or lowest number.
Confirm ties before reuse. To build one from a brief see
`references/sampled-options.md`. Keep the follow-up on a separate page.

If `data.choice_copy_restoration` lists an archived copy, obtain the
original multiple-choice SQ payloads for every referenced ID. Pass them
to `restore_choice_copy(template, questions=recovered)` with the saved
`archived_questions.choice_copy_templates[qid]`. Check the tested choices
when the controllers were displayed but left blank. Keep missing sources
unresolved until confirmed.

For deleted Likert follow-ups with a missing axis, run
`ep surveys import-qsf survey.qsf --include-archived-questions` and inspect
`data.matrix_carry_restoration`. Retrieve the template by ID from
`report.archived_questions.matrix_carry_templates` in Python. Pass it to
`edsl.interop.qsf.restore_matrix_carry` with the reviewed inputs for its mode.

- For `missing_row_source`, pass the confirmed source matrix payload as
  `displayed_rows_from`. Matching export IDs alone cannot establish the link.
- For `selected_columns`, supply `rows` as an ordered ID-to-label mapping and
  `column_order` with every fixed and carried ID. Each selected scale point
  appears once, even if several rows received it.
- For `piped_rows`, provide `columns` in display order keyed by the surviving
  recode IDs. An unanswered source row contributes an empty string.

The result contains a separate two-page `survey`, its `humanize_schema`,
`row_keys`, `column_keys` and `recodes`. Use the keys to distinguish
identical captions. The live survey stays unchanged. Keep the template
archived whenever the missing inputs cannot be confirmed.

With `--include-archived-questions`, inspect
`data.total_confirmation_restoration` for deleted three-row allocations
with a broken numeric reference. The importer preserves the two validation
rules, their original prompts and the invalid source. Confirm the intended
row and both prompts before reusing the pair. When the intended row is
the remaining local slider, use `restore_total_confirmation` with an explicit
locator mapping. The resulting page requires all three entries and asks
for approval when the sum differs. It uses reviewed static prompts in
place of same-page text pipes and Coopr's standard validation feedback.
The original survey stays unchanged.

For a deleted checkbox listing unanswered matrix rows, inspect
`data.matrix_followup_restoration` with `--include-archived-questions`.
Ask the author to match each retired row ID to a distinct unassigned ID.
Do not pair the lists by position. Pass the confirmed string IDs without
the optional `x` prefix to `edsl.interop.qsf.restore_matrix_followup`
using `archived_questions.matrix_followup_templates[qid]` and
`row_map={"4": "18"}` for a single replacement. Test both sides of the
display threshold. Check that answered rows disappear before shuffling,
that surviving fixed rows stay last and that a reload keeps the same draw.

If a deleted slider uses selected or unselected matrix rows, look in
`archived_questions.carry_forward_blocks` for its runnable pair. If
`data.matrix_slider_restoration` reports a missing answer ID, inspect
the locator and current scale. Use study records to choose a replacement.
Pass the saved `archived_questions.matrix_slider_templates[qid]` and
`answer_id` as a string to `edsl.interop.qsf.restore_matrix_sliders`.
Reopen the separate pair and check zero, one and several matching rows.
Keep the original locator if the intended answer ID remains unknown.

For a choice between two statements or a scale between opposite
adjectives, use `QuestionMatrix`. Give each row a stable key. For three
columns a row can have `cell_labels={"pace": ["Slow", "", "Fast"]}`.
Use `format={"type":"bipolar"}` on that question in Humanize. To shuffle
the rows set `randomize_items=True`. Inspect `data.bipolar_matrices` for
imports and check that both endpoints still select their original column
after reloading and shuffling. For missing advanced layouts, require a
confirmed position policy. Preserve `ConsistentScaleReversal` if present.
It does not by itself establish whether any row should reverse.

For a deleted bipolar grid, check `data.bipolar_row_templates` in the CLI
output. Supply both endpoints for each row in their original left-to-right
order. For example, `restore_scale_rows(template, {"7": "Cold:Hot"})` keeps
the pair together as one matrix row. Verify the column order and whether
partial answers are allowed. The saved scale cannot recover missing endpoints.

If the deleted grid has rows but no answer columns, `data.scale_restoration`
points to `restore_scale_columns` in the same module. Supply ordered answer IDs
and labels, then verify the row order and any shuffle in the separate result.
Use study records for historical labels. Check any title and both endpoint
captions on the restored prompt. For a deleted Profile grid with conflicting
IDs, `restore_profile_columns` requires every answer ID mapped to a distinct
saved cell key. Keep the original template until that mapping is verified.

Inspect `data.matrix_displays` before interpreting a missing scale. A bulleted
list can be an instruction. When building from a brief, group a heading and
one SurveyMessage per example on the same page. Shuffle just the example
names with `fixed_page_slots=True`. For a timed illustration check the image
file and timer together. If `following_grid` is present, verify the next
page owns the shuffled response rows. Keep ambiguous cases under review.

Use `QuestionMatrix` and Humanize `format={"type": "carousel",
"advance_on_select": True}` for one statement at a time. Check
`data.matrix_carousels` for SACV imports. Test navigation, whether choosing
an answer advances the item, progress visibility and stored row keys.

Check `data.forms_without_fields` for optional forms imported as messages.
Make sure the text can stand alone without an answer. If the brief asks for
a response, use a free-text question per field. For deleted forms or required
choice questions, inspect `data.input_templates` and call
`restore_input_rows(template, {"8": "First", "2": "Second"})` from
`edsl.interop.qsf` with the supplied IDs and labels. Review required status
and the restored prompt separately before adding it to a new survey.

### Grade a counterbalanced quiz

When a brief calls for balanced presentation of several quiz orders,
build one ordered block list per arm, with unique answer names for each
copy. Use a shared-state balanced allocator to choose an order once.
Gate each arm on its assignment. A `QuestionCompute` after the arms
should select the sum for the allocated order, even when a replay
contains answers from other orders. Use stable keys for picture options.
For optional training, put the second assignment and score inside the
training gate. Control respondents must leave its counts unchanged.

For a QSF, inspect `data.rotation_scores`. Match the allocation answer
to the corresponding `rotation_inputs` map and calculate the expected
integer total from the source grading rows. Compare `score_question`
with the displayed total and any stated payment. Recheck after resuming.
A repeated score pipe can create a text field such as `33` from a score
of 3. Confirm the author's intent before using that field.

For independent sections, use a separate assignment for each draw.
Read each `score_parts` entry using its own `allocation_question`, add
the selected subtotal and count `fixed_inputs` once. For example, two
three-item sections and one fixed item give seven possible points at
one point per correct answer. Test all pairs of assignments with full
credit on inactive copies and zero on active ones. Check the respondent
sees zero. On a retry, change the first and second scores independently.
Compare every feedback label with the source category ID. In a
single-choice weighted mean, include scored zeros and omit blanks and
ungraded choices. Check the blank result when nobody answered any item.

### Read successive values of one field

Inspect `data.sequential_writes` after `ep surveys import-qsf`. Group by
`flow_id` and read each `entry_index` starting at zero. A single flow
element that writes the same field repeatedly leaves its last value for
the next branch. A randomizer with only that one element still runs all
its entries together. Verify the final text and the allocation counts
after resuming an attempt. Check with the author if earlier entries look
like intended treatment arms.

When building from a brief, give each assignment its own
`QuestionCompute` name, such as `initial_label` and `revised_label`.
Read the latest available name at each decision. If the brief calls for
a balanced choice among labels, use a balanced allocator and put the
alternatives in separate arms.

### Read a field before and after a draw

A respondent can arrive with a value for `arm` and later receive a random
assignment to that field. For a new design, name the scenario reader
`incoming_arm` and the allocation result `assigned_arm`. Route the opening
page on the first value and use the second in all follow-ups. Test with
opposite labels and with a missing input. Verify that the first page never
changes when only the draw changes.

A branch can contain a Group that first writes a label and then draws
a message using that label. Keep the label and draw in execution order.
For a skipped full shuffle, compare `fallback_fields` in the report with
the prior assignment. If `data.pre_branch_inputs` lists an incoming field,
test with an explicit ScenarioList value and again with a blank. Check
the exact spelling against the questionnaire and verify that a later
conditional write changes only subsequent reads. On resume, confirm the
same message and no extra reservation.

For a QSF with display logic before a complete pick-one assignment, inspect
`data.pre_draw_inputs` in the import receipt. Confirm the scenario column
or the default blank value with the survey author. The `replaced_by` flow ID
identifies the draw. Inside a branch, a comparison can use a score computed
earlier on that path even if the score stays blank on other paths.
For map-based scores, check `data.inactive_regions` and run
`ep skills show edsl-surveys --reference references/image-regions.md`.

For a multiple-choice `SubSet`, compare the exported count with
`option_sample_size` in `ep surveys show`. Rehearse a selection and a draw
that omits the option. See [sampled options](sampled-options.md).
A selection rule alone cannot establish which other options appeared.

For a later display condition on a repeated notice, replay each sampled
copy and a path that skips them all. See `references/message-exposure.md`.
For live choice tests, inspect `data.recovered_page_tests` for operators
restored from an editor description. Check the locator and both answer
paths. In `data.appended_choices`, a fixed grid can have new rows inserted
between surviving ones. Compare their positions with `ChoiceOrder`.

For repeated feedback inside a balanced pick-one group, keep the
allocation and the trial draws separate. Use one shared-state allocation
at group entry. In each round, read an earlier required single-row slider
or a prior numeric field, then use `QuestionCompute` for each dependent
value in order. Use one `QuestionRandom` for a fresh draw in that round.
For example, convert a bounded score to odds, divide the odds by one plus
the odds, multiply by 100 and subtract a random integer from 0 through
100 inclusive. A positive difference and a nonpositive difference can
select complementary feedback messages. Test the exact tie as well as
both extremes. Skip all calculations outside the selected group.

After importing with `--allocation-scope`, check `data.arm_calculations`.
Match each `arm_flow_id` to the allocation, then check the field names,
operands, random bounds and source flow IDs. A pair of consecutive branches
covering both choices of a required radio question can vary the first
formula and share the remaining writes. Verify both selections. The
importer checks ranges for sums, differences, products and division.
It accepts a positive literal base above one and at most ten raised to a
bounded input in the range −100 to 100. Review any
`data.arm_calculation_reviews` in the source editor. The importer leaves
unmatched parentheses unresolved.

For a calculation that feeds later routing, inspect `data.field_calculations`.
Follow each `operands` entry back to its source question or earlier assignment.
For `SelectedChoicesRecode` products, compare explicit integer codes by option ID
even after a shuffle. Test a zero, a missing answer and an edited choice. Read
`unresolved_fields` before relying on sibling scores. Check that each operand
points to the intended question, especially in long repeated products.
For `default_recodes`, verify every inferred code against the study codebook.
For `DeletedRecode`, inspect `data.field_calculations[].deleted_recode_inputs`.
These are inferred zero factors in output-only scores from binary choices in
Trash. Compare all downstream fields with released outputs or confirm with the
author. Keep live answer guards and never fill a missing definition with zero.
The importer only infers consecutive codes when choice order matches IDs
1 through N and the source has no recode map or option randomization.
Check zero, blank, negative and boundary values. The arithmetic importer
leaves a missing input or a division by zero blank. A blank fails ordered tests.
Confirm that behavior with the survey author.

When building from a brief such as “show the average of two required ratings
and ask why if the average exceeds 8”, place both numerical questions before
a `QuestionCompute(question_name="average", question_text="{{ (a.answer + b.answer) / 2 }}")`.
Pipe `{{ average.answer }}` into the summary. Skip the follow-up when
`{{ average.answer }} <= 8`. For optional ratings, guard missing operands
before computing and specify what the follow-up should do with a blank.
For a cap or floor, use a separate compute and pipe its final value.
Keep any randomized inputs tied to their original draw.

For a rounded random price, add a `QuestionRandom` named `unit`, then
a `QuestionCompute` with `question_text="{{ unit.answer | rounded_draw('0', '3', 2) }}"`.
Compare and display the saved price. Test a tie, a price one cent above
the response and a price one cent below. On import, trace the two questions
in `data.rounded_draws`. When different treatment columns can show the
same slider, test each column, an inactive route and stale answers from
another visit. Check both the branch and the displayed amount.

For a branch or display rule on a slider or an independent numeric box,
match the row by source ID even when the page shuffles. Test zero, blank,
the boundary value and a skipped source. For [counts of matching rows](numeric-row-counts.md),
inspect `data.numeric_row_counts` and run `data.numeric_row_count_guide`.

For a horizontal slider with both a start and a default, continue without
moving the handle. The submitted answer should equal the default, including
zero. Check each row by choice ID after shuffling.

When the distance between stops cannot be expressed at the configured
precision, compare `data.slider_ticks` with every position. Test two
neighboring stops that round to the same answer and a number that falls
between selectable answers. Use `data.slider_tick_guide` to build one.

For a uniform Likert row sample, inspect `data.matrix_row_pools`. Match
`uniform_matrix_subset.pool`, `sample_size` and `rows` to the source.
Use one saved `QuestionRandom` fraction per draw. Remove each selected ID
before drawing again. Read the resulting `QuestionCompute` membership
when testing whether a row was displayed. Check the submitted `row_ID`
key for scoring, answer piping or tests of a specific response. Try an
omitted row and a visible row left blank. Only the second was displayed.
Reopen the page and confirm the same row keys and order. Keep any fixed
row in its original slot. A uniform draw needs no shared allocation scope.

For an unresolved block shuffle, check diagnostics for each question
inside the draw before changing the order. On a shuffled page with a
captioned image, verify that the original file follows its caption. On a
single slider with only spaces or line breaks for text, check that the
range label is available to the model, `format.show_prompt` is false
and respondents still see the scale captions.

For a uniform slider sample, inspect `data.slider_row_pools`. Compare
`uniform_slider_subset.pool` and `sample_size` with the source. Follow
`question` to the saved membership result. If `not_displayed` is present,
leave one visible row unanswered. Check that the next bank shows exactly
the remaining IDs and that refreshing either page preserves its order.
When `displayed` is present, compare each bank's row IDs and order with
the first page, including unanswered rows. Check each branch and revisit
each timed page. Use [matched rows](matched-rows.md) to build this design.
For `hidden_slider_rows`, verify the named controls never appear. When a
timed page samples whole banks, every row in the chosen bank must appear
together with the fixed prompts and a single clock.

For evenly presented rows, import with `--allocation-scope` and inspect
`data.allocations`. Match each `balanced_matrix_subset` or
`balanced_slider_subset` to its source question and map `rows` by choice ID.
A grid with 40 sampled slots and two fixed rows needs 42 answers when
required. Check the two fixed positions after changing the row seed. For
nine sliders drawn from sixteen, each respondent sees nine. Run sixteen
distinct respondents and check that each slider appears nine times. Resume
one attempt and verify identical row IDs, order and reservation counts.

For an edited matrix, inspect `fixed_export_ids` in the allocation.
Compare each recovered row ID to the numbered export tag and check the
fixed position after a second draw. Avoid matching rows by label or index.

Check `data.distinct_spellings` on randomized pages. If a draw assigns
`Arm` and another display test reads `arm`, leave the latter blank unless
an exact scenario column supplies it. Rehearse both arms and a separate
scenario with `arm` filled. Verify the visible questions and page timer.
For branch conditions, preserve spaces in scenario keys. A draw setting
`"group"` leaves `"group "` blank. Check each draw with the separate input
omitted, then supply its exact key. If response data exists, compare
display indicators by draw before deciding whether to correct a typo.

For a full slider shuffle, a retained consistency switch is harmless only
when the advanced layout explicitly lists an empty reversal pool.

For a grade prompt, compare `data.slider_value_labels` with the study codebook.
Vary earlier course answers and verify the resolved prompt on the next page.
Read `data.deleted_ratings` before reusing a deleted scale. Confirm the tick
count and the role of any saved choice link. An archived slider can copy
all displayed rows when none can be hidden. Check the IDs and row order
after reopening the archive.

For sliders, inspect `data.midpoint_keyboard_starts` and run
`data.slider_start_guide` when present. A partial table can leave the
thumb at the minimum while the keyboard starts at the midpoint. Reopen
the survey and match source row IDs to the saved names after shuffling.

For numeric matrices, inspect `data.numeric_cells` to match each field
to the source row and column. Check which question the validation rule
actually names. A copied rule may require only an earlier answer on the
same page. Try leaving later cells blank and check both range endpoints.
See [matrix budgets and independent entries](matrix-budgets.md).

For matrix budgets, match the row and column IDs in `data.budget_cells`
to the source. Run `data.budget_guide` to build and validate two budgets
on one page. In the report, see `questions[].budget_cells` for each
placement and the corresponding questions in the archive.

For Constant Sum bars or sliders, check whether the author requires a
specific total. Use `QuestionBudget` for a required allocation. For
independent ratings, create a numerical question for each row, keep them
on one page and specify the slider bounds and appearance in Humanize.
Inspect `data.independent_scales` and `data.archived_independent_scales`
for the imported row keys. Try two values that exceed the nominal sum
together. Check the thumb positions before submitting either value.

When a Constant Sum bar or slider lists conflicting totals such as
`50, 100`, inspect `data.scale_totals`. The draft leaves the question
unmapped. To check available evidence, use a local Qualtrics response
CSV with column names, descriptions and ImportIds in the first three
rows. The importer matches both `<tag>_<row>` and `<QID>_<row>` for
each whole-number scale. The receipt includes only aggregate counts in
`data.scale_total_evidence`. A response that matches neither total can
indicate a different survey version or a validation problem.

```sh
ep surveys import-qsf study.qsf -o draft.ep --scale-total-evidence responses.csv
ep surveys import-qsf study.qsf -o confirmed.ep --scale-totals confirmed.json
```

Copy only author-confirmed entries from `data.scale_totals`, keyed by
question ID. Preserve the survey ID, digest, row IDs and source total.

- For separate controls with no required sum, set `independent` to `true`.
- For one required sum, set `independent` to `false` and add an integer
  `total` selected from the original list. This produces a `QuestionBudget`
  with whole-unit sliders in Coopr. Review `ConfirmedScaleTotal` because
  the sliders run from zero to the selected total and replace bar styling
  and scale captions. The original maximum must cover the total. With
  active custom starting positions it must equal the total.

In Python, for a confirmed sum of 100 on QID17, use the original source
for both calls. Replace QID17 with the corresponding ID in your export.

```python
from edsl.interop.qsf import import_qsf

draft = import_qsf(source)
decision = dict(draft.scale_totals["QID17"], independent=False, total=100)
report = import_qsf(source, scale_totals={"QID17": decision})
```

A CSV supplied alongside a fixed decision must agree on every complete
row for that question. Resolve version conflicts before launch. Check
all rows on the same page and the shuffle that contains them.

For a budget with a write-in, follow `data.budget_row_guide` and match
`data.budget_row_inputs` to the source choice IDs. Put the amount and
text on the same page and check that changing the text leaves the sum
unchanged. Test the branch that hides the budget as well.

For repeated allocations, compare \`data.budget_calculations\` with the
embedded-data flow in order. Follow \`data.budget_calculation_guide\` for
a keyed payment example. Test an omitted amount, zero, an overpayment
and both outcomes of any final threshold. Inspect `blank_thresholds`
for ordered tests of numeric embedded fields. An explicit empty string
makes that term false. Exercise the other terms in any OR group. Confirm
the threshold with the author and flag omitted or null operands for review.

For `data.numerical_pictures`, check each arm with its original scenario
file. Keep the picture in `prompt_content` and its file reference in the
numerical question text. Verify the row label, unit and bounds after an edit.

For Constant Sum text boxes, inspect `data.numeric_rows` and run
`data.numeric_row_guide` from the import response. Test the two levels of
randomization separately. The page can move among the blocks, and the
inputs can swap positions on that page. Compare answers by source choice
ID in every order. A running total alone does not require a fixed sum.

For Advanced block randomization, compare each `Undisplayed` list to
`data.excluded_question_placements` from `ep surveys import-qsf`. A true
`always_hidden` means the importer verified exclusion at every placement.
Check that `NotDisplayed` routes still fire when the source and target blocks
swap order. Use `--include-archived-questions` to inspect the unused definitions
in `archived_questions.questions` with location scope `undisplayed`.
When building from a brief, leave excluded items out of the block’s draw
and keep them in a separate question bank for reuse.

Start with `ep surveys import-qsf study.qsf --output draft.ep --report import-report.json`. Add `--strict` to save only the report and return exit code 5 when findings need review. Inspect the report’s `questions` and `diagnostics` for active source IDs, partial mappings, and native question limitations. The Python equivalent is `report = import_qsf(path)` followed by `report.as_survey(strict=True)`. For outstanding source features:

1. Inventory the questions, blocks and survey flow in `SurveyElements`. Follow the block and flow references for presentation order. For each question, record its `QuestionID`, `DataExportTag`, wording and selector. Use `ChoiceOrder` for display order. Resolve each skip condition’s `ChoiceLocator` ID to its saved answer label. Retain recodes separately for reporting.
2. Map the items into an EDSL survey using `ep surveys create` and `ep surveys add-question`. Match single versus multiple selection. Translate display logic and piped text explicitly. For example, an EDSL follow-up referring to a question named `location` can use `{{ location.answer }}`.
For a block element with `SkipToDestination: ENDOFSURVEY`, attach a post-answer stop to its source, e.g. `ep surveys add-stop-rule survey.ep --question consent --expression "{{ consent.answer }} == 'No'"`.
3. Save a table of expected paths from the QSF. For a question shown only to locker users, list a locker answer that should show it and a home-delivery answer that should skip it. Exercise those answers in the saved EDSL survey, check the actual question sequence and rendered follow-up wording, and compare them to the table. If the source is a live test link, traverse those paths there too.

Check post-answer jumps in `skips`. For a numerical entry, test zero,
blank, the exact threshold and values on either side. For a text entry,
check that a leading zero survives. The source must be a single field
and the target must be an unambiguous forward destination. Confirm the
destination after reopening the saved survey with `next_question`.

A timed choice can lead to a second timed page for only some answers.
Test each choice after reloading the survey. An answer with no matching
prompt skips the second group and its timer. For unused blocks, check
`data.archived_timer_inactive_choices` after running `ep surveys import-qsf`
with `--include-archived-questions`. Compare the original choice IDs with
the menu before editing a rule. A replacement at the same position has
a different ID and does not inherit the old follow-up.

When building a timed follow-up from a brief, ask the required choice on
an earlier page. Apply the skip rule to the follow-up and bind the timer
only to its page. If a balanced assignment selects which choice to show,
use the same scenario field in both rules. Try changing the answer and
check that a hidden alternative cannot trigger the follow-up.

Run `ep surveys import-qsf study.qsf --include-archived-questions --output study.ep`
and inspect `data.archived_timer_inputs`. Each entry identifies the prior
questions and any original draw used by the separate archived survey.
For a shuffled block with `choice_history`, supply actual earlier visits
with `edsl.interop.qsf.with_choice_history`. Pass displayed QIDs and a
mapping of QIDs to selected choice IDs. An unanswered prompt still counts
as seen. Keep the returned scenario attached and replay both visit orders.
See the archived timers reference in the edsl-human-survey skill.
Review `data.archived_editor_passages` before reusing a deleted display.
These entries preserve the blank original prompt alongside a reference
to the alternate editor copy. Supply its original images with `--graphic`.

When a choice label includes a prior answer, keep the answer key fixed
even if two labels could look identical. For example, this follow-up
uses the respondent's city and requires a reason for changing it.

```python
from edsl import QuestionFreeText, QuestionMultipleChoiceWithOther, Survey

city = QuestionFreeText(question_name="city", question_text="Which city?")
review = QuestionMultipleChoiceWithOther(
    question_name="review", question_text="Keep this city?",
    question_options=["keep", "change"],
    option_labels={"keep": "Keep {{ city.answer | verbatim }}", "change": "Change it"},
    write_in_options={"change": "required"},
)
survey = Survey([city, review])
```

Put `city` on an earlier page. A written answer such as `change: Lima`
uses the key. For a QSF import, compare `data.keyed_write_ins` with
`data.choice_keys`. Try selecting a required option without a reason,
then enter one and go back to edit the city.

Inspect `data.replaced_recipient_inputs` for each scenario field a branch
may replace. Test the incoming value, a missing column, and two successive
matches. Each later prompt should see the last assignment on its path.
Keep the source row keys when a matrix uses these values in row labels.

For a confirmation step, inspect `data.branch_answer_copies`. Make the
original trigger the screen and the correction pass, then reverse them.
Test a path without the confirmation page. Check required text and any
additional format constraints separately. For a new design, use a
`QuestionCompute` with `result_type="text"` after submission, extract
the selected correction with `write_in_text` and mark respondent text
`verbatim` when rendering.

For `data.conditional_choice_slots`, try a scenario that hides the fixed
option and one that shows it. Resolve the option list before calling
`replay_option_draw`. In a new checkbox design, include the fixed labels
in `options_to_pin` and keep the `inline_other` label in every possible
list. Confirm a refresh preserves the order and a hidden answer fails
validation.

For a full shuffle with a write-in choice, include its label in the
option list and add the question to `questions_to_randomize`. Use
`options_to_pin` only if the label should stay in one position. After
`ep surveys import-qsf`, inspect `data.shuffled_write_ins` for the
labels, text requirements and pins. Check `data.archived_shuffled_write_ins`
separately for archived questions. Reopen the survey and try several
seeds. Confirm the text box follows its label and the submitted text
still belongs to the original choice.

A picture choice can also accept text. Use the same key in
`question_options`, `option_content` and `write_in_options`. For example,
give `choice_4` the content `[{"field": "graph_d"}]` and the mode
`"optional"`. Attach the graph as a scenario file. A respondent who
selects the graph and enters “rising” submits `choice_4: rising`.
Verify the file and the text box together after a shuffle. Keep the
library filename private because it can reveal the answer.

For a shuffled multiple-choice question, compare the saved pool and fixed positions with the live IDs in `Choices` and `ChoiceOrder`. Check `NextChoiceId` before treating an extra number as retired. A missing live ID, duplicate or ambiguous gap still needs review. Draw several seeds with the saved `options_to_pin` and verify that each live option occurs once. Test a required write-in by submitting another choice, its bare label, whitespace and a filled answer. Only the bare label and whitespace should fail. For example, `write_in_options={"Other": "required"}` accepts `Other: Bicycle`.

For [a field shuffled alongside pages](shuffled-page-fields.md), inspect `data.shuffled_literal_writes` and check the blank value if an outer branch skips the shuffle. For several balanced samples under one `parent_flow_id` in `data.allocations`, run `ep skills show edsl-shared-state --reference references/independent-samples.md`. Confirm every allocator runs once, each state ID is distinct and each flag controls the right questions.

For [shuffled field assignments](field-shuffles.md), check `data.field_shuffles` and the answers before and after the next draw. An unconditional full shuffle of literal rows can establish a default for a later pick-one. A complete pick-one can pipe earlier resolved fields into a row before a conditional overwrite. If the branch is skipped, verify that the previous value survives. Treat unresolved sources and references between siblings inside a shuffle as review items.

For a balanced draw inside each group with eligibility based on earlier answers, inspect `data.allocations` in the import receipt and `data.balanced_allocations` after reopening the survey with `ep surveys show`. Compare `state_id`, `machine` and `scope_group` together on the reopened survey. Check which answers supply each `eligible_question`, then test an empty pool, a single option and several eligible options in every group. Run `ep skills show edsl-shared-state --reference references/eligible-by-group.md` for a construction example.

Keep nested pick-one assignments as separate draws. With an equal choice between one site and a second draw over two sites, expect shares of one half, one quarter and one quarter. Check `report.assignments` for each level. Replay the direct path and both nested paths, verify the skipped allocator has no side effects, and check downstream branches after reloading. A sparse child that never ran must leave its sibling’s field values intact.

When branches share output fields, write down the value expected after each branch.
For example, route by language, balance two topics, then balance two examples per topic.
Use one allocator per draw. For four participants per language, verify one exposure
to each example and no reservations for the other language. Include a participant
who bypasses both branches. For literal writes after the example page, inspect
`data.allocations[].fields_after_blocks` and pipe the final field question into
a follow-up. Check that an omitted label retains the incoming value or starts blank.

Check `data.appended_choices` after importing an advanced shuffle. For each
entry, compare `fixed_ids` with the trailing choices in `ChoiceOrder`, or
with the choices immediately before `before_fixed_id` if supplied. The
second case requires a complete leading pool followed by an intact fixed
ending. Check inferred positions against exported display-order columns
when available. An insertion inside the shuffled pool remains ambiguous.

When `retired_ids` is present, compare `remaining_pool_ids` to the brief.
For one surviving choice, expect a stable list. Otherwise rehearse several
draws with the same pinned choices or matrix rows. Check that a write-in
stays attached to its row. Never substitute a new ID by its position in a
deleted pool. Use exported display orders when available to test the
inferred fixed suffix.

If `data.block_question_reviews` is populated, inspect the settings listed
for each flow ID. Rehearse the saved block draw with `ep surveys check-paths`
and repair each question before fielding. For example, a missing answer pipe
can leave the block order intact but the respondent could see a literal
Qualtrics token. Rerun strict import after fixing the source.

For a brief asking to shuffle brands while keeping two final responses
fixed, place those responses last, then run the following on a survey with
a `brand` question. Keep any existing randomizations with `--add`.

```sh
ep surveys set-option-randomization survey.ep --add --question brand --pin-options '{"brand":["Other","Decline"]}'
ep surveys show survey.ep
```

Check `data.options_to_pin.brand` and confirm both labels stay in place
over several interviews. For shuffled matrix statements inspect
`data.questions[].randomize_items` and `items_to_pin` instead.

Check `data.missing_library_blocks` after `ep surveys import-qsf`. These
source block IDs point to library content absent from the export. Obtain
a copy with the questions included and check its routes before fielding.
Never substitute an empty control arm for a missing library block.

When the original questions are in another QSF, use
`ep surveys import-qsf main.qsf --library-block BL_screen library.qsf BL_saved -o study.ep`.
The first ID is the empty reference in the host. The last ID is the
complete block in the supplied file. Repeat per local reference. In
Python pass `library_blocks={"BL_screen": ("library.qsf", "BL_saved")}`
to `import_qsf` or `Survey.from_qsf`. Confirm the recorded question IDs
in `data.library_blocks`. Check consent declined, attention check failed,
eligible and ineligible paths. Confirm both the last visible block and
the embedded field written at each exit. Reusing a block in three paths
requires one binding and three routing checks. Never infer the original
questions from the descriptions on a branch.

Check `data.missing_library_surveys` for Flow IDs of incomplete survey
references. A list of block IDs can be present even when the questions
are missing. Keep the reference in its original group or draw when
restoring the contents. Verify `data.adjacent_field_branches` against the
preceding literal write. That evidence applies only at the adjacent branch.

For repeated questions in a full single-page shuffle, pair each entry in `data.placement_shuffles[].source_placements` with the corresponding entry in `questions`. Keep the source order and all repeated IDs. Each placement needs an independent answer. Run `ep skills show edsl-surveys --reference references/page-slots.md` for an example.

For a choice description, compare the copied text to the original choice ID under both answer orders. With two required alternatives, verify that the unselected label switches when the respondent changes the answer. For inline text, try a blank, a different choice and a comment containing braces. Use `{{ feedback.answer | write_in_text("Other") | verbatim }}` to display only the text entered for Other.

Check empty randomizers in context. A zero-of-zero step in a full permutation contributes no pages. In a pick-one draw it is a real alternative. Run the blank and nonblank routes after reload, check the next page and verify that a skipped module never starts its timer. For balanced allocation, verify that the empty alternative keeps its index in the saved state machine.

Test screening exits in both directions. A rejected respondent must stop. For a continuing respondent, check whether the follow-up reacts to a choice on the same page or reads an answer already submitted on an earlier page. A post-answer end-of-survey skip adds a page break even when the QSF has no explicit break element.

For a forced MaxDiff task, inspect `data.best_worst` from `ep surveys import-qsf`.
Map each returned row key back through `rows`, then match its option text
to the source answer ID in `columns`. Keep any `export_tags`. To construct
one from a brief, give `QuestionMatrix` stable row keys, `item_labels`,
two fixed endpoint options and `allow_partial=True, unique_columns=True,
require_all_columns=True`. Use `randomize_items=True` for shuffled rows.
Keep the question required. Reopen it, move a selection onto the occupied
row and confirm that an empty endpoint prevents submission. Check both
directions of every pair and confirm that unchosen rows stay absent.

For a radio ranking, inspect `data.rank_grids`. Build an equivalent
`QuestionMatrix` with stable row IDs, labels in `item_labels`, one-based
string options and `unique_columns=True`. To permit gaps, set
`allow_partial=True` and mark the Humanize question optional. To shuffle
only the rows, set `randomize_items=True`. Try assigning rank 3 by itself
and moving it to another row. Check that the first row clears. Reopen the
survey and exercise correct, wrong and incomplete answers before a retry.

For a drag-and-drop Likert matrix, use `QuestionMatrix` and Humanize `format={"type": "drag_drop", "stack": True, "columns": 2}`. Keep one scale value per statement. Use native row randomization for shuffled cards. Confirm the source layout, then move two statements into the same option, reassign one, clear the other and reload. Check the saved row keys and any follow-up testing that cell. Use a group ranking question only when order within destinations matters.

For a display condition after a sampled block, check the source and follow-up cannot swap order. Save and reload three routes with the choice selected, left blank and omitted from the sample. For a message, confirm that only continuing past it counts as `Displayed`. Check `NotDisplayed` on the omitted route.

For a repeated choice block followed by a conditional question in each
arm, inspect the flow IDs and native names in the crosswalk. In
`ep surveys check-paths`, cover both answers in each arm. For example,
with a follow-up shown for Red, check A → Red → follow-up A and
B → Blue → next common page. Also test changing from A to B with the
old Red answer retained. Only the current arm should control visibility.

Check each decision in `data.block_precedence` against both possible orders. The other group's slider must be required on every route. Submit zero, resume after the break and check that the graphic appears once. For an example built from scratch run `ep skills show edsl-surveys --reference references/between-blocks.md`.

For shuffled `display_round` draws, group reservations by state ID and machine. Check that identical pools share a history and disjoint pools do not. Verify every `unreachable` alternative against its positive self-display condition. Reopen the attempt and confirm the same story appears without a second reservation. For a construction example run `ep skills show edsl-shared-state --reference references/interleaved-rounds.md`.

When a survey assigns a different description to each rating, inspect
`distinct_field_round` entries. Each field gets one draw. Each branch must
exclude its value from every other field in that pool. A respondent sees
each value at most once even if the source lists the choices in a different
order for each round. A second pool can reuse the same words independently.
Use a stable respondent ID, a persistent allocation scope and one shared
allocator per pool. Check the saved slider prompts against the assigned
words and the original pictures. Reopen the attempt before submitting
the ratings and verify that the assignments stay fixed.

A full shuffle can also contain several literal writes to one field inside
each element. When `invariant_routing` is true, each `entry_index` identifies
one source write in order. Every later branch that reads the field accepts
all its declared values. A branch distinguishing two of the values, or
a prompt displaying the field, still requires review.

If a branch always selects one embedded-data row from a pool of one,
preserve the branch and use a conditional `QuestionCompute` for the field.
Look for `conditional_literal_write` with the original inner flow ID.
Check the assigned value, the skipped path and every question that reads
the field. Multiple alternatives still need their allocation policy.

For a follow-up about a visible box or message, reuse the earlier
question's skip rule. Test a visible blank separately from an input
that was never shown. For a dependent choice, change the first answer
so the controller disappears and verify that a saved selection cannot
reveal the follow-up. Inspect jumps that can land between the two
questions. For a repeated numeric page, submit a different value on
each visit and check both branches of the comparison.

For a flow branch testing whether a repeated message appeared, exercise each possible visit and the route that skips all copies. Verify that `Displayed` and `NotDisplayed` use all earlier message submissions after a refresh.

Inspect `data.inactive_choices` after `ep surveys import-qsf`. Match each `qid` and `choice_id` against the authored list and its order. For a display rule, `display_qid` identifies the follow-up. Check any remaining OR term with `ep surveys check-paths` and verify that a removed option alone cannot cause an exit. When a prior choice can be hidden, test the hidden route separately from a visible blank response. Change the route after answering to catch stale selections. For timed follow-ups, verify that each remaining choice reaches the correct page and leaving the choice blank skips the follow-up clock.

For a brief such as “hide registration when the group is full”, use one
completion counter per group. Read it once before the registration page.
Use the same observation for both the closed message and the questions
shown while open. On the next page, read again. If a visible text entry
triggers the quota, test that it was shown as well as filled. Hide it after
an edit and verify that the saved text cannot trigger an exit.

For a group code supplied with the invitation, start with a ScenarioList
column. If a branch can replace the code, save a new value that falls back
to the previous one on the other route. Read the relevant counter again
only when the code changes. At a counting exit, use the latest matching
code. A participant who moved from East to West should count in West
alone. Also test a blank replacement, an unchanged code and a full group
at each check. End the interview immediately on a full automatic quota
and respect the exit's counting policy.

A balanced pick-one draw can give several slots to the same outcome.
For example, one eligible branch writes a group label and four separate
slots end the survey. Keep all five slot IDs in the balanced allocator.
Once the group quota fills, remove only its slot from the eligible list.
When draws are nested, reserve an inner slot only on the selected path.

After QSF import with `--allocation-scope`, inspect `data.allocations`.
Compare `quota_reads`, the saved `eligible_question` answer and the chosen
slot against each leaf draw’s `alternatives`. Match its `flow_id` to
`data.completion_quotas[].exit_records[].flow_ids`. Those exits share one
write per matching counter, using answers and fields available at the
draw. An exit with `CountQuotas=No` keeps its slot but skips that write.
Test an open group, a full group and an early exit. Check that an early
exit skips the normal completion write even when both conditions match.

For a cross quota used in a branch or an automatic exit, inspect `data.completion_quotas`
after `ep surveys import-qsf` with `--allocation-scope`. Each cell has
its own shared counter. The `subquota_id` is the zero-based index in
`CrossLogicDef`. The `cell_id` gives the coordinates, such as `1X0`.
A branch can read a different cell from the one the respondent matches.
Check the authored index even when the respondent's answers suggest a
different cell.

EDSL compares completed interviews with the exported `source_occurrences`.
For 1.25 the first whole count at or above the threshold is 2, shown as
`limit`. Check fractional thresholds against the original study before
launch. The importer checks the complete grid against its percentage
axes. A saved integer `OverrideOccurrences` must agree with that cell's
`Occurrences`. The report retains both `override_occurrences` and the
original `percentage_target`. For example, a target of 5.26 becomes a
limit of 6 unless the source explicitly sets the cell to 5.

To build a comparable study, collect age as a number and group membership
as a single choice. Use one `completion_quota(limit)` per combination.
Read the matching counter once both answers have been submitted. If full,
end the interview before the next page. Record a qualifying completion
only at the appropriate exit. A separate overall counter can be checked
at entry and again before the final write.

The importer recognizes single-choice axes and a numeric interval with
inclusive integer bounds. Test both endpoints, both adjacent values and
a different group. Fill one cell and confirm that a neighboring cell
stays open. Check `exit_question` and `discard_on_exit` on the automatic
stop. When the source excludes that exit from counts, neither the cell
nor an overall counter should advance.

After import, inspect `data.completion_quotas` in the CLI result. In
`checks`, `display_page` identifies a visibility read within the named
flow visit. A check with `after` tests for a match and can trigger its own
`exit_question`. The ordered names in `recipient_versions` identify the
incoming code and subsequent replacements. For an undeclared contact
field, supply the exact key listed in `contact_inputs`, including spaces.
Check that the editor and the quota condition agree on the spelling.
A missing value cannot match a nonempty code.

A later field assignment can make an earlier answer eligible. For example,
suppose a panel supplies `ready` and the survey writes `ready=yes` after
the main task. The quota requires a selected region and `ready=yes`.
Keep both versions of the field. Check the incoming value when the region
page submits, then check the new value if the quota has not already
matched. A full quota stops the respondent at the first matching check.
An open match counts once on completion. In the CLI, `recipient_gate`
lists the two field names in order. Try an incoming yes, no and blank
with a full counter and an open counter. An entire page may shuffle if
all choices used in the condition still submit together.

A quota can combine an earlier single choice with an integer score.
For example, assign a band from the age answer, then check each
combination of region and band. A region-only quota can stop the
respondent on the first page. The combined check runs after the whole
score assignment. Verify that only one band can match and that filling
one cell leaves other cells open. Overlapping conditions with different
exits can still require an explicit priority.

When a branch refers to a missing simple quota, inspect
`data.quota_references`. A listed counter is a possible target. Verify
its definition and limit with the author before using it. Copy the
mapping to JSON and set each `replacement_id` to a confirmed counter
from `counter_limits`. Keep the source hash, flow IDs and limits intact.

```sh
ep surveys import-qsf study.qsf -o review.ep --allocation-scope wave1
ep surveys import-qsf study.qsf -o confirmed.ep --allocation-scope wave1 --quota-references references.json
```

In Python, pass the mapping as `quota_references` to `import_qsf`.
The original export remains available in `report.source`. The execution
copy changes both references in the test and keeps the existing counter
and limit. If the study needs a separate counter, recover its definition
before importing. Never infer the target from its name alone.

When an overall panel quota ID is missing, check
`data.inferred_quota_references`. With an allocation scope, the draft
can use a single existing completion counter when the entry branch
sets `gc=3` with a quota reason, all early exits exclude counts and
only the final completion writes `gc=1`. The limit comes from the
counter's `Occurrences` field. A number in a display label can be stale.

Confirm the counter and limit before fielding. The draft warns and
`--strict` stops before saving. For confirmation, copy
`data.quota_references`, fill in `replacement_id` and pass the JSON to
`--quota-references`. The confirmed mapping takes precedence. To test
a new design, use a shared completion counter. Start one below the
limit, finish one eligible session and verify the next entrant stops
before the first question without changing any counts.

**Review a duplicate outside a panel group.** With an allocation scope,
inspect `data.inferred_quota_membership`. A draft can use the only
selected `PlaceInAll` group's explicit list when the named counters
share a quota exit URL and suppress increments. One unreferenced
counter named `New Quota` outside that group must repeat exactly one
listed condition, have a limit of 100 and use the default message.
The original definition stays in the source. This is an inference
about the panel design. It can change eligibility and exit counts.

For example, with limits of 100 outside the group and 130 inside,
test otherwise eligible attempts 100, 101, 130 and 131 under each
decision. Check the exit flag, counter increments and any earlier
limits. The CLI warns and `--strict` stops before saving. To confirm
or override the draft, copy `data.quota_membership`, preserve the IDs
and limits and set `include` to `false` or `true`. Pass the JSON using
`--quota-membership membership.json`. If including the counter, check
`data.quota_exit_conflicts` before choosing an exit order.

When two exits differ only in whether they count the response, EDSL
compares the conditions for each pair with opposite counting rules.
For example, one age cannot satisfy both 18–30 and 31–40. Two
overlapping age bands that both suppress increments can share a page
with a counted band that is disjoint from both. No priority is needed
in that case.

For an unresolved page, `counting_pairs` lists potential overlaps as
`[counted_id, suppressed_id]`. A pair stays on the list if the importer
cannot prove the conditions disjoint. `count_first` and `suppress_first`
are alternative full orders for testing. Neither is applied automatically.
These fields are available only when the other ending settings agree.

```python
from edsl.interop.qsf import import_qsf

draft = import_qsf(source, allocation_scope="review")
page, = draft.quota_exit_conflicts  # Example with one unresolved page
print(page["after"], page["counting_pairs"])
for mode in ("count_first", "suppress_first"):
    trial = import_qsf(source, allocation_scope=mode, quota_exit_priority=page[mode])
    print(mode, len(trial.quotas))
```

Use separate state for the two trials. Fill both counters, leave a
third matching counter one place from its limit and test a respondent
who matches all three. Both trials should end the response. Then try
someone who matches only the third counter. A counted exit can fill
that last place. Confirm the priority with the author before launch.
For a mixed policy, pass the confirmed IDs in order, highest first,
using `quota_exit_priority` or repeating `--quota-exit-priority`.

A QSF may declare an automatic counter outside its only `PlaceInAll`
group. Inspect `data.quota_membership` before enabling it. Each unlisted
ID has its original `group_id`, `limit` and an unset `include`. Ask the
author whether the counter belongs in the group. Copy the mapping to a
JSON file and fill in every `include` with a confirmed boolean. Keep
the IDs and limits intact. A false decision leaves the definition in
the source and omits it from execution. A referenced counter cannot
be excluded.

```sh
ep surveys import-qsf study.qsf -o review.ep --allocation-scope wave1
ep surveys import-qsf study.qsf -o confirmed.ep --allocation-scope wave1 --quota-membership membership.json
```

In Python, pass the same mapping as `quota_membership` to `import_qsf`.
Review `data.quota_exit_conflicts` again after confirming membership.
If two full counters could stop the same person with different counting
policies, supply a separate confirmed order using `--quota-exit-priority`
once per ID, highest first. The order of the exported definitions does
not establish priority.

For branches that assign a segment without an incoming column, inspect
`segment_versions`. A skipped assignment keeps the previous value. A new
code checks the new quota immediately. If either check sees a full segment,
that stage ends the interview. Otherwise only the current segment counts at
completion. Test a respondent who qualifies for both branches and one who
qualifies for neither.

Use `terminal_matches` to locate completion codes written just before an
explicit stop. A passive counter reads the code only on a matching,
countable exit. Verify that a screen-out, an unrelated exit and a natural
finish all leave it unchanged. When a page also has forward jumps, inspect
`data.deferred_jumps` and check that a full quota takes precedence.

A single flow declaration can contain a random integer and arithmetic
on independent contact columns. To compare the integer with a later text
entry, save the draw once and pipe that same value into the message and
the branch. Test both an entry containing the displayed digits and an
entry that omits them. Use this comparison only for survey routing.

An export can retain quotas tied to questions outside the live flow.
Inspect `data.inactive_quotas` for the source IDs, thresholds, unplaced
questions and dependencies. For a fresh study, a positive counter cannot
fill if every path to a match requires an unavailable selection or display.
A closure that requires that counter to be full cannot trigger either.
EDSL skips state allocation only after proving this for the entire group.
Recheck the source before restoring any block or carrying over prior counts.

An explicit screen-out may also specify a static message. Supply the
library text with `--completion-messages` and check the matching marker
in `survey.completion_messages.by_question` and `survey.discard_on_exit`.
The Coopr browser shows the notice once, without saving a response or
issuing a message token. Refreshing the page shows a generic notice.

For an advanced `DisplayMessage` exit with both library IDs absent, check
`data.unkeyed_exit_messages` in the CLI report. Match its `scope` and
`flow_id` to the source survey and exit. Supply the original plain text
through `--completion-messages` or the Python `completion_messages` argument.

```json
{"@flow:SV_example": {"FL_24": "Thank you for participating."}}
```

Reimport and check `supplied` and the message on the selected exit marker.
A partial library reference or duplicate flow ID still needs review. A
default exit with its override switched off inherits the survey ending.
An explicit custom message with Show Response Summary switched off can
retain old confirmation settings. Verify that the message appears after
submission and that the respondent sees no extra review page.

Check `data.discard_on_exit` before fielding. Follow `data.discard_guide` and rehearse every listed route in Coopr. A quota exclusion and a decision to discard a submission are separate settings.

For a fixed total with individual limits, check `data.budget_limits`. Follow
[the per-option example](budget-labels.md#set-limits-on-individual-budget-amounts)
to test an allocation with the right sum and a missing or out-of-range amount.

For [constant sums labelled by earlier answers](budget-labels.md), check `data.labelled_budgets` and `data.choice_keys` on import. Follow `data.budget_label_guide` to check allocations after saving. Check the source IDs even when the labels match.

If all branches in a pick-one draw have the same condition, [screen before drawing](screened-draws.md). Check that the skipped path preserves any incoming field and that the selected path writes its code at the right point. For timed follow-ups, reopen the Humanize companion and check the timer group for each submitted page, including visits when no follow-up appears.

For a [conditional shuffle inside a sampled arm](conditional-arm-shuffles.md), rehearse the control arm and every inner order. Check the skipped page in both the first and last position. Keep the parent assignment fixed when the screener hides a page.

For writes at the end of shuffled pages, inspect `data.shuffled_page_writes`. Match each source arm to its block and check the saved [last eligible value](last-eligible-page.md). A skipped sibling should forward the previous code. In a nested draw, verify every parent alternative and a failed entry condition.

For Likert rows with `Selected` or `NotSelected` display logic, check that the choice question was submitted in a preceding block on the same route. Compare [selected and unselected rows](selected-matrix-rows.md) by key, including a blank submission. An omitted arm must skip both grids.

For an earlier matrix cell, check the source row and column IDs before
comparing answers. Test blank rows and change an earlier answer after a
retry. For numeric recodes, inspect the answer scale. An unfiltered
`AllChoices?displayLogic=0` copy uses the source labels even with no
answer. Inspect `copied_choices` for its local IDs and check the new
question's own order and recodes.

Check matrix column conditions by source answer ID. Run the [matrix example](matrix-rows.md) for a submitted count. A row contributes once when it includes the option, regardless of row order. A skipped matrix fails even a comparison with zero.

For repeated groups, check a positive selection and its follow-up messages on each visit. Put conflicting answers on the two paths to expose a stale binding. For `data.inactive_display_sources` with `reason="unplaced"`, verify there is no live placement for the original `qid`.

Inspect `data.inactive_display_sources` for positive display tests across exclusive arms. Match `draw` to the assignment, `source_arm` to its zero-based alternative, `qid` to the source and `display_qid` to the follow-up. Confirm the intended question ID. Test both arms and any independent OR term. A full shuffle can visit both blocks and needs a separate check of the order.

When a balanced pick-one has an empty control, verify that the control still gets a reservation with an empty `questions` list. Check that everyone rejoins at the next shared page. Do not treat an unavailable library block as a control.

Inspect `data.allocations[].alternatives[].implicit_empty_blocks` for local Standard blocks whose export omits the question list. Check each ID against the author’s design. Run a control and a treatment through the follow-up draw. Confirm the same field value selects the follow-up even when the control displays no pages. Repeat after all arms fill and check the source’s no-match route.

Check `data.inactive_branch_sources` for `before_first_placement`. A positive test before its source cannot trigger on a fresh response. Keep the later question in place, try both answers to any earlier OR term and check that the saved survey takes the correct path. If building from a brief, put the controller before the branch on every route. Check `data.empty_branches` for top-level branches without actions. An empty predicate above an actual stop needs review.

**Repeated follow-ups.** If each round ends with a two-choice question
asking whether to continue, check `data.repeated_followups` in the CLI
report. An extra empty branch around the last selection test can be an
editor artifact. EDSL infers that the wrapper adds no test only for a
repeated sequence of at least three rounds with at least two intact
parallel sequences. The copies within a sequence must match, with only
the continuation question omitted from the final round. Check the cited
`peer_flow_ids`, the final `source_qid` and all item display conditions.
An inference is flagged for review. Test both answers on the penultimate
page. A confirmed `--empty-branch-conditions` decision overrides it.

For a new design, give each round distinct question names. Gate each
successive round on its preceding continuation answer and preserve the
entry condition. End the last round without another continuation prompt.
Keep screen-outs and quota decisions separate from these page rules.

For `data.empty_branch_conditions`, identify which actions run when
every parent condition passes. Ask for evidence of a constant decision
at that point. Copy only confirmed entries into a JSON object keyed by
flow ID. Keep all IDs and set `take_branch` to JSON `true` or `false`.
Pass the file with `--empty-branch-conditions decisions.json`. Omit
unresolved entries. A missing respondent-dependent test requires the
original rule. Never infer a decision from a stop label or the number
of completed responses. Reopen the saved survey, test both sides of the
parent and verify each nested condition and the exact exit flag. For a
new design, express the intended conditions directly in skip rules.

**Country screens with a blank inner test.** Check
`data.inferred_country_screens` after `ep surveys import-qsf`. In an
entry sequence with two separate single-choice screens and distinct
screened messages from the same library, a blank branch can wrap the
only exit under a country mismatch test. The draft keeps the outer
test and treats the inner branch as an extra level of nesting. This is
an inference about eligibility. Verify the exact exit ID with the author
before fielding. The CLI warns and `--strict` stops before saving.

For example, if the test excludes countries other than FR, check that
BE reaches the screened message while FR and a blank country continue.
Test any earlier device gate first. To confirm or override the draft,
copy the corresponding entry from `data.empty_branch_conditions` to a
JSON mapping keyed by its flow ID, preserving the hash and examples.
Set `take_branch` to `true` to retain the exit when the country test
matches or `false` to skip it. Pass the file with
`--empty-branch-conditions decisions.json`. If another condition was
intended, recover it before launch.

For an empty branch inside a country check leading to a screened message,
inspect `country_screen.when_parent_reached` in the decision entry. Each
example lists a country code and the exit flow ID for each value of
`take_branch`. A blank code means an unknown country. A null exit means
only that this screen does not fire. Other screens can still end the survey.
For example, with `CountryCode NotEqualTo US`, an unknown country and US
both bypass this screen. CA reaches the exit only with `take_branch=true`.
Test on a path where no earlier device or consent rule stops the visit.

These examples show EDSL behavior under each assumption. They cannot
establish the original Qualtrics behavior. Copy the complete current entry,
including `flow_sha256` and any examples. Change only `take_branch` after
confirmation. Regenerate decisions when the flow changes or a saved
record predates the digest.

For an `InactiveAdmission` finding, match `data.inactive_branch_sources[].flow_id`
to an alternative in `data.allocations`. Check the full predicate, including
any OR terms. An unplaced question cannot supply a positive display or
selection test. If every arm depends on it, replay a fresh attempt and a
resume. Confirm that no assignment was taken, incoming fields survived and
the next shared page appears. Restore any missing consent step before use.

Review `inactive_branch_sources` for a deleted or unplaced question before using the survey. Verify that a missing screener was intentionally retired. A positive test on that item contributes false. Exercise both outcomes of any remaining OR term and check the saved survey stops at the correct exit.

For a branch on a submitted browser header, inspect `data.user_agent_fields` in the `ep surveys import-qsf` receipt. The source must capture User Agent on an earlier visible page. In Humanize, give that capture a unique `user_agent_field` and include `user_agent` in its exported fields. Coopr uses the submitted header on resume. A missing sample satisfies neither Contains nor Does Not Contain. A header is self-reported and unsuitable for identity or access checks. Disclose collection to respondents. When simulating these paths in EDSL, provide a representative header in the named scenario field.

For a balanced page sample repeated under mutually exclusive branches, check `data.shared_page_allocators`. Each listed block uses one set of counts. Each placement has its own question names. To build this design, draw a single introduction, branch on the selected introduction and reuse the same scoped EDSL balanced allocator for each occurrence of a given sample. Use a separate allocator for each distinct sample. Reopen a response and verify that a skipped branch consumes no assignment. Fixed browser captures belong on the displayed sample page. Timers and browser captures use the same automatic page breaks as the prompts.

For example, suppose both routes sample one of two messages, A or B, then ask a different follow-up for each message. Use the assignment from the current route for `Displayed` and `NotDisplayed` on later fixed pages in that branch. A message can appear without an answer. If another page depends on the follow-up answer, require both the matching assignment and the selected answer. Test both routes and check that the skipped route shows no follow-ups.

Inspect `data.inactive_field_draws` for top-level randomizers explicitly set to select zero alternatives. The importer preserves the original draw in the source report and creates no assignment when every alternative contains only unused literal embedded data. A live field reference, unknown action or inconsistent count keeps the draw under review. To build a new survey with a disabled treatment, omit that allocation until you intend to collect it.

When a brief asks for one of two sets of wording after consent, use one
balanced allocation after the consent gate. Reuse its selected index for
every field. For imported groups with a single embedded-data declaration,
check the group IDs and values in `data.allocations`. Compare all the assigned
values against the same source row, including keys differing only in case.
Rehearse a refusal and verify that it takes no allocation. For a draw at
entry, check the attached balanced ScenarioList instead.

Inspect `data.show_response_summary` for surveys ending with a printable
copy of the answers. Use `ep skills show edsl-human-survey --reference references/response-summary.md`
to rehearse the early and normal paths. Check `data.response_reviews` for pages before
submission and `data.response_summary_on_exit` for receipts on selected paths.
Restore `data.missing_confirmation_messages` using the confirmation library IDs.
Test edits on the exact set of questions drawn for each respondent.

When screening before a balanced draw, give the refusal code its own
computed answer and end that path before reserving an alternative. Set
the completion code from the same draw as the treatment. Every group must
supply its value before its first page. For an import, match the IDs in
`prior_exit_writes` to `data.exit_writes`. Check that a refusal consumes no
slot and that each later completion takes the exit for its own code.

To build a timed feedback page, group the message and attach a Humanize
page timer. Route to the message with a survey rule. When importing, match
`data.timed_jumps[].target` to the timer and check that its page contains
the named `destination`. Try both sides of the threshold, equality and a
blank answer. With a jump on display, reach the optional question and leave
it blank, then hide it and verify that the jump no longer runs.

For slider feedback, compare `current.answer > baseline.answer` after
submission. Render the difference on the timed page only when both
answers are numeric. Check the score IDs and `prior_locator` in
`data.timed_jumps[].slider_difference`. If `inferred_from` is present,
confirm the deleted reference with the author and test the alternate route
after changing the first answer.

For a recap after a required single choice, put each follow-up behind
the corresponding option and start the recap on a later page. Test both a
standard choice and a write-in on every route. For imported recaps, compare
each `data.redundant_choice_pipes[].sources` key with the original gate
options and confirm that the missing ID contributes no text.

### Draft independent bars from recorded sums

Use this when a Constant Sum bar or slider lists conflicting totals. The
default import keeps the question open for review. To try independent
controls, supply the three-header numeric Qualtrics CSV from the same
version and opt in to a draft.

```sh
ep surveys import-qsf study.qsf -o trial.ep --scale-total-evidence responses.csv --apply-scale-total-evidence
```

Every ambiguous question needs a complete response below the smallest
listed total and another above the largest. EDSL checks the prompt,
row labels, tags and ImportIds. The CSV needs distinct nonempty
`ResponseId` values. Each answered scale must be complete, with whole
values in range, `Status=0`, `Progress=100` and `Finished=1`. An entirely
blank scale contributes no evidence. The importer keeps aggregate counts
in `data.applied_scale_total_evidence`. It leaves the original decision
in `data.scale_totals` unset.

```python
from edsl.interop.qsf import import_qsf

trial = import_qsf(
    "study.qsf",
    scale_total_evidence="responses.csv",
    apply_scale_total_evidence=True,
)
print(trial.applied_scale_total_evidence)
```

`Survey.from_qsf` accepts the same options. Strict mode rejects the
draft. Observed sums can rule out a proposed limit for those responses,
but a changed questionnaire can produce the same evidence. Confirm the
fielded version and the intended validation with the author. For a
confirmed import, replace both evidence options with
`--scale-totals confirmed.json`.

### Confirming a feedback formula

Run `ep surveys import-qsf study.qsf -o draft.ep --allocation-scope pilot`
and inspect `data.arm_formula_repairs`. For a malformed expression such as
`$e{ 2 * e://Field/prior - 1) }`, check the intended offset and grouping
with the study author. Removing a parenthesis can still produce the wrong
probability. Save the mapping as `formulas.json`, keeping the flow ID,
field, original expression and source hash. Change only `replacement`
to the confirmed QSF formula. Import again with `--arm-formula-repairs
formulas.json`. Check both choices and the unselected group.

This option applies only to a syntax error in an identifiable numeric
write. A correction must pass the same input, arithmetic and range checks
as the original calculation chain. A single decision cannot change a
shared write in both branches. EDSL preserves the original QSF.

### When a missing question controls entry to every group

Inspect `data.admission_displays` when all alternatives of a balanced
pick-one draw require the same absent question to have been displayed.
By default the draw stays closed. If a trusted system records that
display outside the survey, confirm the question and every listed branch,
including nested branches. Save that entry in `displays.json` and set
`external` to `true`. This enables a lookup for each respondent.
Provide the listed `scenario_field` in the attached ScenarioList. Only
Boolean `true` admits that respondent. Missing values, `false`, numbers
and strings skip allocation. Test each case before distributing the survey.

A record of display cannot establish consent. Collect any required consent
separately and control access to the scenario data. Never populate this
field from a respondent-controlled URL. If the missing question belongs
in the survey, recover the original content and placement before launch.

```sh
ep surveys import-qsf study.qsf -o study.ep --allocation-scope pilot \
  --arm-formula-repairs formulas.json --admission-displays displays.json
```

Use either option independently. The Python arguments to `import_qsf`
and `Survey.from_qsf` are `arm_formula_repairs` and `admission_displays`.
Recheck decisions after changing the source. A stale hash fails validation.

### Follow-ups from side-by-side ratings

For one radio scale, use a `QuestionMatrix`. Give personalized statements
stable row keys and put the rendered text in `item_labels`. Keep optional
descriptions in separate `QuestionFreeText` answers on the same page.
In Humanize, map each row to its input through `row_text_questions`.
For a table with an additional essay column, use a `QuestionSideBySide`
text column. Check long responses in the survey preview.

After submission, `matrix_column_condition(grid, "No", ">", 0)` from
`edsl.surveys.rules` tests whether any row answered No. To require five
Yes answers, use `matrix_column_condition(grid, "Yes", "==", 5)`.
A skipped table cannot satisfy either test. Exercise partial answers and
both paths after shuffling the rows.

In `ep surveys import-qsf`, inspect `data.table_scales` for each projected
matrix. Match the parent ID and nested column ID before interpreting a
selection or count. Answer IDs refer to response options, independent of
export recodes. The archive retains alternate captions in
`archived_row_translations` alongside the primary language. Verify them
before reusing a translated table.

If a whole-survey panel requests `load_existing_session` in
`data.panel_sections`, the trusted host must look up and resume the
respondent's existing attempt before creating a new attempt. The Boolean
`verified_field` controls admission. It cannot restore prior answers.
Keep this handoff outside the participant's control.

### Score a single-column table

To count the senses a respondent used, ask one Yes or No question per
row in a matrix. Keep the answer keyed by row when the rows shuffle.
A compute question after the grid can count the selected labels.

```python
from edsl import QuestionCompute, QuestionMatrix, Survey

grid = QuestionMatrix(
    question_name="senses",
    question_text="Which senses did you use?",
    question_items=["Sight", "Touch", "Hearing", "Smell", "Taste"],
    question_options=["Yes", "No"],
    randomize_items=True,
)
score = QuestionCompute(
    question_name="sense_count",
    question_text=(
        "{{ senses.answer.values() | select('equalto', 'Yes') | list | length "
        "if senses is defined and senses.answer is mapping else 0 }}"
    ),
)
survey = Survey([grid, score])
```

Use a separate branch decision when a skipped export must stay blank.
Zero points and a write that never ran are different results. If the
same step copies a comment, keep that text verbatim. Test the bypass,
zero, one, all five and a comment containing template delimiters.

In `ep surveys import-qsf`, check `data.graded_tables` for category IDs and
the original row and option mappings. On a graded Qualtrics side-by-side
table, the parent grade uses `AnswerID` for the column and `SeriesID` for
the option. The nested column uses `AnswerID` for the option. The importer
checks both copies before counting each cell once. Integer points can be
negative or differ across rows. Recodes are independent of points.
Conflicting copies and graded multi-column layouts require review.

Check `data.score_exports` for scores saved alongside independent labels,
literal values or text responses. Supply any runtime date listed under
`unresolved_fields` before relying on the exported record.

### Names and rating scales in alternative groups

Keep one text question per group. Put it before the shuffled blocks.
Use stable answer keys and `option_labels` for personalized radio choices.
An empty label between two anchors is still a selectable response.
Test the labels with a name, a skipped answer and literal template characters.

Check `data.deleted_entry_pipes` for a single-answer choice that reads a
text box found only in the trash. Each row maps original choice IDs to
deleted question IDs in `choices`. The corresponding Python question
record uses `deleted_entry_pipes`. EDSL keeps the answer key, leaves the
unavailable text blank and reports `DeletedEntry`. Strict import rejects
the draft. A name in the prompt may refer to a different person.

Review the complete sentence with the study author. Restore the intended
source in the QSF before fielding if the label needs a value. Check the
choice keys on a saved survey and preview with two different recipient
names. A default, an unknown source, an active placement, a blank option
or a collision after substitution prevents this automatic translation.
See [Qualtrics guidance on invalid piped text](https://www.qualtrics.com/support/survey-platform/survey-module/survey-checker/common-user-mistakes/).

After `ep surveys import-qsf`, check `data.excluded_entry_pipes`. If the
prompt reads a text box confined to another arm of a pick-one draw, its
value is blank. Check the two zero-based arm indices and confirm the author's
intent before launch. The importer leaves the option labels tied to their
own sources.

Check `data.recovered_question_orders` for `copied_fixed_id`. The exporter
can leave a fixed position pointing to the original block. Recovery requires
matching saved draft prompts in every position, the original pool and slot
pattern, and compatible response definitions. Only the position transfers.
Confirm the replacement ID, local wording and recodes against the copy.

### Restoring an archived screening question

If a screen ends with an invalid OR condition, inspect `data.restored_screens`
in the draft from `ep surveys import-qsf`. EDSL can propose moving one
deleted radio question to the end of the preceding block. Confirm that
the study should still ask it, where it belongs and which choice should
trigger the exit. A shared export tag can also belong to a separate
consent question. Check the question IDs and the text of both questions.

Save the entire mapping as `screens.json`. Change only `operator` from
`null` to `Selected` or `NotSelected`. For example, if choosing Yes is
required to continue, verify that `choice_id` identifies Yes and use
`NotSelected` to end the interview when Yes was not chosen.

```sh
ep surveys import-qsf study.qsf -o study.ep --restored-screens screens.json
```

The Python entry points `import_qsf` and `Survey.from_qsf` take the same
mapping as `restored_screens`. The record includes a hash of the source.
A stale decision or edited placement fails validation. Without a decision
the question stays in the trash and the branch remains unresolved. After
restoring it, test each earlier condition, both radio answers and any
separate consent exit. Check the next page for eligible respondents.

### Copied choice tests in parallel branches

Inspect `data.paired_branch_operands` from `ep surveys import-qsf` and
the `PairedBranchOperand` warning. A copied test can retain the question
IDs and description from another route. EDSL uses the local question
named by both `LeftOperand` and `ChoiceLocator` only when the other
question belongs to a later, mutually exclusive route. Both routes
must have matching source positions, matching flow structure at the
source and test, corresponding export tags and the same binary choice IDs.
The opposite route must test the same choice at the same position.

For example, a question named `decision_A` may lead to a follow-up in
route A while `decision_B` occupies the corresponding position in B.
Check `qid` against the original choice paths and `copied_qid` against
`witness_flow_id` in B. The source retains both IDs. This interpretation
cannot establish how a particular Qualtrics deployment handled the conflict.
Verify both choices and the skipped case with the author before fielding.

When building from a brief, use distinct question names and a separate
skip rule for each route. Check the route selector and the local answer
before showing a follow-up. If a random draw can skip the local question,
test that an absent answer leaves that follow-up hidden.

### Instructions and breaks in shuffled groups

Inspect `data.ordinal_groups` after `ep surveys import-qsf`. When every
group increments the same initialized counter and writes the same set
of literals for every possible next position, the importer can determine
the next instructions from the saved block order. This requires a full
permutation. A partial sample, conflicting updates or a missing case
leaves the draw under review.

Each `ordinal_fields` entry links one group to its EDSL readers. The first
position uses the initial literals and any named Scenario columns in
`recipient_inputs`. Later positions use the preceding group's update.
The `ordinal_result` entry records the final values for subsequent logic.
An inner shuffle can count completed trials and show a message between
them. Check `trial_position` for the position reader, the message and
the answer names corresponding to saved fields in `export_answers`.
Those names refer to answers in the EDSL result. Check the label and
numeric formats before exporting a data file.

For a new design, call `survey.randomize_block_order` with one named
block per task. Put a hidden `QuestionCompute` at the start of each
task. For example, `{{ run.block_positions['tasks']['ratings'] }}`
yields the one-based position of block `ratings` in order `tasks`.
Use this position to select instructions. Give a nested trial order
its own name and position reader. Use a before-question skip rule to
hide the break when the inner position equals the trial count. Save
the plan and reuse it when a respondent resumes. Try every task first
and last, stop a trial early, and confirm that the following task still
uses its own position.

Inspect `data.counter_pages` after `ep surveys import-qsf`. Match each
visit's `question`, `row_id` and `value` to the source block. The
`stop_column` is an answer ID. Choose its label on the first page,
on either side of a group boundary and on the last page. Also continue
all the way through. Check `result` and confirm that exactly one of
`recap.messages` appears when there is a recap. Check the outer shuffle
and any other field writes separately.

For a new design, group a SurveyMessage and a required one-row
QuestionMatrix for each visit. Give every visit a new name. Use
`matrix_column_condition` with `survey.add_rule` to jump to a hidden
QuestionCompute on stop. Compute the earliest stop, defaulting to the
last count. Use `survey.add_skip_rule` to hide recaps for other counts.

Inspect `data.blank_entry_pipes` after import. A message or form sharing
the entry page shows a blank, even when an in-page condition reveals it.
`QID7/3` means field 3 of form QID7. To repeat a submitted answer in a new
design, put the recap in the next question group. Test the draft and the
submitted value separately.

For a scale with repeated labels, use distinct answer keys and map each
key to its score before showing a recap. For example, `5 [2]` and `5 [12]`
can mean −5 and +5. Check both answers after shuffling the scale and check
that a skipped question contributes a blank.

For a balanced sample of groups, inspect `data.group_membership_fields` by flow ID.
Match the alternatives of the `balanced_block_subset` in `data.allocations` to the
leading field writes. An unselected group keeps its earlier literal default or
a blank value. A later debrief can use these flags.

A program can select several topics, then assign a condition independently
inside each selected topic. For example, draw two of eight topics and show
one of two messages per topic. Keep the program assignment, topic sample
and each topic's condition in separate shared-state allocators. Use the same
respondent ID for every reservation. Shuffle the groups with native block
order. Each group carries its condition draw and pages together. A skipped
program makes no topic reservations. A skipped topic makes no condition
reservation. Do not let a moving group read another group's pending fields.

After import, check `data.sampled_group_draws` for the balanced assignments
inside each group. Resume with the same ID and compare the topic flags,
condition fields and pages. Test the unselected program too. Verify that
each selected topic has one condition and every skipped topic has blank
fields. For a page shared by treatment and control, inspect
`data.control_page_timers`. A clock with `when_none_served` runs when none
of the listed messages is on the page at load time. The importer requires
a known set of assignments with a visible message for every other value.

An ordered comparison on a declared recipient text column reads a decimal
number. A blank or nonnumeric value fails the comparison. Equality still
compares text, preserving leading zeros. For unused timed blocks that depend
on live choices and random integers, inspect `data.archived_timer_inputs`.
Replay the saved input pages separately. The live survey keeps its original
flow.

For a full shuffle of tasks, a task may itself choose one set of pages and record a condition. Keep the assignment with its task. Every alternative must write the same private fields at the same boundary, before or after its pages. Test both task orders, then verify the condition used by the debrief. A sibling task that reads the condition could run first and still needs review.

For a required Rank Order text box page (`RO/VR` or `RO/HR`, `TX`)
fed by `ChoiceGroup/SelectedChoices`, check `selected_rank_entries`.
Each source choice ID has an answer key and a numerical question name.
Supply every picture with `--graphic IM_id path`, including photos that
might fall outside a sample. The source checkbox must require a fixed
number of selections. Only selected keys get inputs, in source order.
With validation set to None, repeated numbers and gaps are allowed.
Custom constraints and balanced draws require separate review.

In the CLI summary, `archive_block` is null for live pages. With
`--include-archived-questions`, use the named `carry_forward_blocks`
entry to inspect a restored pair separately. If a CAPTCHA stops export,
read `error.details[0].selected_rank_entries` and the saved report.
Run `ep skills show edsl-surveys --reference references/sampled-options.md`
for a construction example.

For optional rank text boxes with validation set to None, use one
`QuestionNumerical` per row on the same page. In Humanize, group the
rows with `numeric_row` formatting and turn off the total. Keep answers
keyed by the source choice ID through a full row shuffle. The importer
preserves ties and gaps and adds no inferred range. Check that convention
before fielding, especially if the prompt asks for consecutive ranks.
Inspect `data.rank_text_boxes` in the CLI output, including `archived`.
For an optional select-box ranking, use `QuestionRank` and Humanize's
`initial_ranking="empty"` so that leaving the list untouched records no
answer. A completed list must contain every item once.

For a Contains or Does Not Contain branch that reads a numeric entry as
text, check `data.numeric_entry_searches` after `ep surveys import-qsf`.
Match `source_question` to the numeric response and `question` to the
computed text used for routing. Coopr can preserve `0012` or `12.00` even
though both have the numeric value 12. Without a submitted spelling the
comparison uses the stored number as text. A blank satisfies neither
test. Rehearse both spellings and an absent value. Contains tests a
substring, so a short code can also match inside a longer one.

Inspect `data.conditional_tables` after `ep surveys import-qsf`. Each entry lists all possible row keys. Try each controlling choice and check the rows on the next page. Edit the choice and confirm hidden cells disappear from the draft. For a Loop & Merge table, use the visit's `loop_row` together with the original column ID to identify each answer. An empty optional contact field can hide a row. Check its spelling against the source before supplying it through a ScenarioList.

To build a comparison from a brief, give `QuestionSideBySide` stable keys and separate display labels. For example, set `item_labels={"a": "Outbound", "b": "Return"}` and `question_items="{{ ['a', 'b'] if trip.answer == 'Round trip' else ['a'] }}"`. Ask `trip` on an earlier page. If every row can be hidden, add a skip rule for that case. With a column keyed `used`, a one-way answer looks like `{"a": {"used": "Yes"}}`. A full shuffle moves each visible row across all columns together.

For a side-by-side comparison, inspect `data.piped_table_headings` after import. Each entry lists the column keys whose labels depend on earlier embedded data. A balanced draw can swap two labels together. Test both orders, submit different ratings in adjacent columns and confirm the answers stay under their original keys. Missing assignments and headings that can coincide require review.

When building from a brief, use fixed column keys on `QuestionSideBySide`. Set the label of column `"4"` to `"{{ left.answer | verbatim }}"` and column `"9"` to `"{{ right.answer | verbatim }}"` after assigning `left` and `right`. Use `randomize_items=True` to shuffle the rows together across both columns. A row answer such as `{"4": "Low", "9": "High"}` retains those keys in either order.

For a comparison table with pictures, supply each original file with
`--graphic IM_id file.png`. Inspect `data.picture_tables` and
`data.archived_picture_tables`. Each value lists column keys with pictures.
An empty list means the pictures appear only in the prompt. When building
from a brief, use a fixed `QuestionSideBySide` with stable column keys and
ScenarioList files. Reference each file in the question text. Use Humanize
`prompt_content` above the table and `column_content` keyed by column for
headings. An image node such as `{"tag":"img","field":"left","width":100}`
uses a file from that prompt. Verify the image order and submit different
ratings in adjacent columns to check that the answers retain their keys.

For a timed comparison, supply each original with `--graphic IM_id file.png`.
Include the pictures in the feedback. Compare `data.reading_passages` with
the number of pictures in each message and check their order and sizes.
A `Media` warning can mean the message still has a URL in place of an image.

For device-dependent question visibility or branching, inspect
`data.device_types_field`. Replay the same scenario with that field set
to `["mobile", "iphone"]`, set to `[]` for desktop, and omitted for unknown.
With no observation both positive and negative device tests fail. A skipped
page must leave browser measurements blank.

For `missing_slider_threshold` in `data.inactive_branch_sources`, the
source has no definition or placement for the numeric row. An ordered
comparison requires two numbers. It fails even at a threshold of zero.
The importer checks that the field starts at zero, that only this branch
can set it to one and that every message using the missing amount requires
one. Those visits retain their guards and show a blank amount if inspected.
Check `threshold`, `flag`, `write_flow_id` and `prompt_visits` against the
saved results. A similarly named slider can change who qualifies.
Use `--slider-sources` only for an intentional, confirmed change.

If a branch and a prompt reference a missing numeric slider, inspect
`data.slider_sources`. Supply `--slider-sources approved.json` only with
confirmed records. Keep the missing ID as the key and fill in
`replacement_qid`. Recheck the threshold, all language variants and
the prompt on each route, including a stale answer on another route.

Match a timer in a reused block by `qid` and `flow_id`. Test each visit.
A missing predicate on one visit blocks deployment even if the other
has a timer. Replace any `data.archived_flash_objects` before restoring
a block. Their file references preserve the source without playing it.

Open the JSON file at `data.report.path`. Look for `skip_if_empty` in
`browser_metadata` and `page_timers` in that file.
Try one assignment that reveals a prompt and one that hides the whole page.
Only the visible route should have a visit and values in the export.
For a timer between a stimulus and a question, verify that the clock
ends on submission, before any feedback based on the submitted answer.
A live reveal remains in the same group.

For repeated trials, keep each stimulus and decision on the same page.
Test a stop on the decision and a skip within the page. If Back is
enabled, change an earlier answer to bypass a completed trial. Check
that its old decision can no longer end the survey.

For a decision with a conditional follow-up, open both routes and inspect
`browser_metadata`. When `submitted_before` names the follow-up, the capture
belongs on the controller group before the submit. A live reveal stays
inside the same group. Check that either answer produces a single sample
on submission. Keep the original export names and disclose which browser
fields are collected.

Check `browser_metadata` for an `inactive_template`. Verify the source item was alone on its page, including implicit breaks after skip logic. Confirm that Humanize has no capture for its key and that both branches keep their original page sequence. Moving the capture onto a visible page changes what data is collected.

For a blank waiting page, match `data.spacers[].edsl_names` to its page
group and check the Humanize clock. Reopen the page and confirm the same
timer remains bound. For a new design, use a display-only `SurveyMessage`
with a nonbreaking space on its own page and set the timer in Humanize.
Keep `data.archived_spacers` outside the live flow. Check all prompt copies
for text or media before treating an unmapped display as a spacer.

When importing archives, follow `data.timer_restoration_guide` for deleted or unplaced timers (`ep skills show edsl-human-survey --reference references/archived-timers.md`). Keep the two scopes distinct. Verify the original survey is unchanged and restore the timer only on a deliberately chosen page. Check the condition with matching and nonmatching inputs.

When a follow-up depends on submitting a timed page, inspect
`data.timer_presence`. A submitted page with zero clicks passes a
nonempty Click Count check. A skipped page supplies no value. For a
timed card sort, review `data.group_rank_drafts` and check the active
illustrations against the draggable choices. Exercise every draw.

Check `data.browser_metadata` for `fields_outside_order`. A hidden item
can declare seven inputs and list only three in its display order.
Review the full capture with the researcher, including the user agent.

For a condition on Page Submit, check the timer’s `source.choice_ids.page_submit` against the QSF locator. The block must finish before the condition can run, even after shuffling. Verify the `page_submit_field` rule below, at and above the cutoff. Replay a sample that omits the page, check that no comparison matches, and test a refresh after a measured submission. For model simulations explicitly supply the scenario value in seconds.

For a timer with `standalone_message`, check that only the timer occupies the source page. Include implicit breaks after skip logic. Preview both the skip route and the blank page in Humanize, confirm the minimum wait and deadline, and verify the timing export uses the original tag. Investigate any lost neighboring prompt before launch.

For advanced question shuffles, check the page boundaries in `FixedOrder` using `QuestionsPerPage`. A timer alone in a fixed slot keeps its own page even when the questions on either side change places. For example, with five shuffled questions followed by a timer and five slots per page, the timer occupies the second page. Check `slot_pages` against the timer's `source_page` and preview two different orders. A timer that can move between pages still needs review.

For an `inPage` condition, locate the source and target pages first. If an earlier page already submitted the answer, inspect the skip rule with `ep surveys show study.ep`. Rehearse a match, a nonmatch and a blank answer. For a live choice on the same page, check the Humanize `in_page_conditions` and change the selection before advancing. A local display rule can work while its enclosing Authenticator still requires separate configuration. Review all remaining flow diagnostics.

For shuffled blocks, test at least two block orders and check the answer shown by each follow-up after a refresh. A display condition may force a submit even without an explicit page break. In a repeated block, check the answer from each visit. When branches share a text or number entry block, submit different values on the two paths. Verify that the later block on each path shows its own value and that a missing answer stays blank. A reference after the paths merge still needs review. For a matrix, verify statement order separately from scale order. A stored consistency checkbox alone does not request scale reversal.

When a completion page quotes a random identifier, inspect `random_integer` and `preserved_by` in the report. Confirm that the displayed code uses the saved draw after refresh.

For [score percentages](score-percentages.md), inspect `data.score_percentages`
in the import response. Check the original and rescaled fields in order.
A fixed cutoff can be another earlier field with one guaranteed value.
Try a total just below the cutoff and one that rounds up to it.

When a later branch replaces a category score, follow `data.score_replacements`
in order. Compare the [original and updated scores](score-snapshots.md) with
the branch taken and skipped. A skipped question adds zero. A skipped write
keeps the preceding value.

For an estimate followed by shuffled confidence questions, keep the
estimate first in its group. Shuffle whole follow-up blocks within that
group, then let the outer draw move the group as a unit. Use numerical
skip rules on the submitted estimate. Check both boundaries and confirm
that each response reveals exactly one interval in each follow-up block.
Verify `$e{q://QID6/ChoiceNumericEntryValue/1 + 1}` against the row ID.
If feedback includes a picture, pass the file with `--graphic` and check
the caption, file and footer after a changed response. An unresolved
row layout on another grid can still appear in `question_reviews`.

For a conditional payout, read `data.conditional_slider_updates` from
`ep surveys import-qsf`. Confirm the slider row in `answer_inputs` and
the prior values in `field_inputs`. To build one from a brief, ask for a
whole-number bid, draw the price once with `QuestionRandom` and save the
price with `QuestionCompute`. Use the saved comparison to gate the lottery.
Keep duplicate alternatives if three slots win and two lose. Compute the
final balance on every route, preserving the initial balance for a skipped
lottery. Check equality, one unit on either side, every slot and both signs.

For a retry in a later block, point `question_options` at `{{ [pick.answer] }}`
for the earlier single choice named `pick`. Skip the retry when the first
answer is correct, blank or no longer on the active route. Change an earlier
gate after answering to test for a stale selection.

For running totals, find `conditional_calculated_write` in the report and use its `fields` mapping to inspect the saved answers. Replay the first award, an increment, a skipped update and an exact threshold. Check the total again after refresh. For a repeated graded block, check `data.score_visits` in `ep surveys import-qsf`. Each entry identifies a block visit (`visit_flow_id`), the questions graded on that visit (`score_inputs`), and the stored totals (`fields`). Replay a first-pass success, a correction, and a final failure. Confirm that only submitted choices from the current attempt contribute to its total. Humanize uses `preselect_from` to carry an editable answer into a retry. The saved survey retains separate answer columns for each attempt. Review unbound scores, unknown operands and categories that mix different block pools. Verify any score shown in a prompt separately from the branch decision.

For a shuffled quiz with retries, use a full shuffle of the same blocks on
every attempt. Put the score write immediately after each shuffle. Keep
the graded questions required and use one category and one field for all
attempts. In `data.score_visits`, match `visit_flow_id` to the shuffle and
`score_inputs` to the current attempt. On a retry, `condition_question`
records entry and `previous_score` identifies the total to keep if skipped.
Check that a failed attempt followed by success replaces the score, that
immediate success survives skipped retries, and that each feedback page
quotes the latest completed score. Subsets and changes to the graded pool
need review.

To rate people named on an earlier page, collect each name in a separate
free-text field. Use a stable matrix key per field, such as `row_3`, and
pipe the name into its label. Include only fields with nonempty answers.
Skip the grid when all are blank. Test two identical names and then clear
one. The remaining row should keep its original key.

To ask someone to choose or rank names they entered earlier, keep a
separate answer key for each form field. Two people named Lee must remain
independently selectable. Use a submitted page for the names. Set
`option_labels` on `QuestionMultipleChoice`, `QuestionCheckBox` or
`QuestionRank`, and set `use_code=False`. If the design has no fixed
choice, add a skip rule for the follow-up when every input is empty.

```python
from edsl import QuestionFreeText, QuestionRank, Survey

names = [QuestionFreeText(question_name=n, question_text="Enter a name.")
         for n in ("first", "second")]
rank = QuestionRank(
    question_name="priority", question_text="Who should go first?",
    question_options="{{ ['host'] + (['a'] if first.answer else []) + (['b'] if second.answer else []) }}",
    option_labels={"host": "Host", "a": "{{ first.answer | verbatim }}",
                   "b": "{{ second.answer | verbatim }}"},
    use_code=False,
)
survey = Survey([*names, rank])
survey.add_question_group("first", "second", "names")
survey.add_question_group("priority", "priority", "order")
inputs = {"first": {"answer": "Lee"}, "second": {"answer": "Lee"}}
assert rank.render(inputs).question_options == ["host", "a", "b"]
inputs["first"]["answer"] = ""
assert rank.render(inputs).option_labels == {"host": "Host", "b": "Lee"}
```

For an optional select-box ranking (`RO/SB`), the source can also be
a matrix of entered names. A `SelectedChoicesForAnswer` locator filters
the names by the submitted column. Check `matrix_id`, `answer_id` and
`flow_id` in `data.form_choices`. Field 3 still has key `field_3`. Its
rank column is `xx3` after two carry-forward steps. Each visit has its own
field bindings. Deleting an entry removes it even if a prior rating remains.

A row's display condition depends on eligibility, including when the
respondent leaves the ranking untouched. A `ChoiceWithLowestValue` pipe
looks up the name attached to rank one in a complete response. An empty
or stale ranking supplies a blank. Check the original single-entry behavior
before launch. See `ep skills show edsl-surveys --reference references/answer-piping.md`
for a construction example.

For a checkbox matrix, inspect `data.matrix_column_limits` after import.
A `SelectedAnswerCount` upper bound caps how many rows can select one
column. A strict bound below four allows three. A limit of zero disables
that choice under validation. A per-row maximum and exclusive options
still apply independently. Import supports conjunctions of upper bounds
on fixed text columns in optional multiple-answer Likert grids.

`data.matrix_entry_forms` maps an optional text form to the submitted
matrix column named by `SelectedChoicesForAnswer`. Each field uses the
original row ID with an `x` prefix, even when the row order changes.
A summary can list the selected labels beside an attached diagram in a
Markdown table. The row's write-in remains a separate answer. Check the
layout and labels before deployment.

`data.unselected_matrix_rows` describes a checkbox of unanswered rows.
A row with any selection disappears. The display count measures answered
rows. EDSL filters the eligible keys before shuffling and keeps surviving
fixed choices at the end. A missing slot for a current row needs review.
Use `archived_questions.carry_forward_blocks` to rehearse a deleted pair
separately from the live survey.

On QSF import, inspect `data.form_choices` for the source field IDs.
`EnteredChoicesTextEntry` filters out empty fields.
`AllChoicesTextEntry` keeps all field positions, including blank labels.
Check that assumption against the original before fielding. The importer
places any additional fixed choices first, then follows the form's
`ChoiceOrder`. For field 3, the answer key is `field_3` and the carried
column ID is `x3`. An authored choice with ID 3 uses `choice_3`. In the
archive, look up the follow-up QID in `carry_forward_blocks` to rehearse
it together with its original form.

For a checkbox followed by “rate each service you selected,” use a
submitted checkbox answer to filter the matrix. Give each option a
stable row key and keep the visible text in `item_labels`. Skip the
matrix when no options qualify. Shuffle eligible rows independently
if the follow-up requests it. In a QSF import, `SelectedChoices` can
supply a single-answer Likert grid within an ordered block. Inspect
`data.selected_checkbox_rows` for the source question, flow visit and
mapping from choice IDs to row keys. Check the selection threshold
as well as the empty case. With a three-option source, try selecting
the last and first in that order, then deselect one. The original
choice IDs should still identify the same rows.

For a one-column checkbox matrix, `SelectedChoices` can supply the
statements in a later single-answer Likert grid. For example, ask which
skills a course helped students develop, then ask them to rate their
prior ability on just those skills. Check `data.selected_checkbox_rows`
for the column's `answer_id` and the mapping from source IDs to row keys.
Shuffle the first grid and select a row with a write-in. The rating uses
the statement label. The entered text stays on the first grid. Clear
the selection and confirm that the rating disappears. A source with
several columns needs a more specific rule.

For a form repeated in different branches, use the fields from the
current visit. Check `flow_id` in `data.entered_form_rows` and try the
same label twice. Both entries should have separate keys. A local
binding can be valid even when the enclosing branch still needs review.

On import, `EnteredChoicesTextEntry` can supply a single-answer Likert
grid or dropdown from a submitted text form in the same fixed sequence.
Inspect `data.entered_form_rows` for the source question and field IDs.
A custom validation rule consisting entirely of local `NotEmpty` tests
joined by AND sets the fields in `data.required_form_fields` as required.
Coopr uses its standard validation message. Check the original wording
separately. Mixed predicates and ambiguous references require review.

For “rate only the services used,” require a submitted single-answer
matrix. Filter a second matrix by each service's answer or use an individual
skip rule per slider. Inspect `data.carried_matrix_rows` in a QSF import.
Bind the source column by answer ID and each service by row ID, even
when the rows shuffle. Rehearse all, none and one qualifying row, then
edit one response and reload. A missing answer cannot establish that a
service was declined. Keep optional sources under review.

For “rank only the services used,” give `QuestionRank` a list template
such as `{{ used.answer | matrix_row_options("Yes", ["Bus", "Rail", "Bike"]) }}`.
Leave `num_selections` unset. Submit the matrix first. Use
`matrix_column_condition(used, "Yes", "==", 0)` from `edsl.surveys.rules`
as the ranking's skip rule. If a single choice wins automatically, skip
counts below two. Test a row with a comma, an omitted row, and a changed
answer. A blank row never counts as a Yes. For a QSF ranking of winners
listed in `data.piped_rankings`, call `report.rankings[name].bind(answers)`
before exporting so each answer goes to its original choice column.
Verify that a designated excluded winner stays out of the final ranking.

For a panel screener, check `data.entry_selection_fields` in the
`ep surveys import-qsf` report. The importer recognizes leading
CloudResearch qualification exits with matching completion routing and
an `aid` recipient field. All selection references must agree and must
refer to questions absent from the QSF. A question in the trash or a
missing library block prevents this inference for that question.

Compare each `entry_selection_input` assignment with the original panel
record. For example, `entry_QID70_3` is true if choice 3 on QID70 was
selected. An explicit false value satisfies a NotSelected test. Each
selection needs an independent Boolean. Confirm that the panel collected
these answers before invitation and that the question and choice IDs
match. The importer cannot recover the original screener wording.

For local runs attach the verified fields to each scenario. Missing or
invalid inputs produce a value of -1 and stop the interview before a
qualification exit. Coopr uses `survey.entry_selection_fields` and requires
a trusted server provider before opening a new attempt. It restores the
same answers on resume. Never sample other people's screening answers or
accept eligibility flags from a link.

To build this design directly, compute a selection from a scenario,
stop on an invalid input, then use the flag for routing. This example
admits respondents who selected a qualifying duty. Review which cases
ended because the input was missing before analyzing admissions.

```python
from edsl import QuestionCompute, QuestionFreeText, Scenario, ScenarioList, Survey

duty = QuestionCompute(
    question_name="duty",
    question_text=(
        "{% set v = (scenario | default({}))['entry_advises'] %}"
        "{{ 1 if v is true else (0 if v is false else -1) }}"
    ),
)
intro = QuestionFreeText(question_name="intro", question_text="What advice do you give?")
study = Survey([duty, intro])
study.add_stop_rule("duty", "{{ duty.answer }} != 1")
settings = {"survey": {"entry_selection_fields": ["entry_advises"]}}
trial = study.by(ScenarioList([Scenario({"entry_advises": flag}) for flag in (True, False)]))
```

Inspect `data.response_quality_fields` before deploying. If present, keep
the `ResponseQuality` finding open until the host can supply these exact
inputs. Use real booleans for repeat and duplicate flags and numbers for
scores, even for 1/0 tests and scores stored as String in the QSF.
Check `data.response_quality_options` for signals identified by an enabled
survey option without a field declaration. Confirm each key with the host.
For local rehearsals, attach a ScenarioList with one row per case.
Test both sides and equality at the threshold, then omit one input and check
that a computed -1 stops the run. On Coopr, require a trusted server provider
and verify that missing inputs prevent opening and a refresh reuses the
same signals. URL parameters, sampled rows and Turnstile success cannot
substitute for a provider score.

Record any differences in routing, validation, randomization, embedded data or browser behavior. Distinguish checks made against an export from behavior witnessed in the original survey.

For a Qualtrics drill-down (`DD/DL`), the importer creates one multiple-choice question. Each option records a path, such as `East ~ Center`. The Humanize format uses the ordered level labels to show linked menus and preserves the source export column and code for each level. Required items allow terminal paths. Optional items also allow partial paths and leave later export columns blank. If the answer tree is missing or inconsistent, inspect the import report before fielding the survey. [Linked dropdown example](https://docs.expectedparrot.com/en/latest/humanize_schema#show-linked-dropdowns-for-one-multiple-choice-answer)

Check drill-down routing with a parent, a complete path, a similarly named sibling and an unanswered menu. `SelectableAnswer` uses the answer ID in the source tree. For a new survey, test the full path for a leaf. To route East and all its towns, include exactly `East` and the paths beginning with `East ~ `. A blank submission should trigger neither side of a selection test.

When the report contains `conditional_recipient_input`, attach a ScenarioList with the exact columns in `fields`. Try both paths with different incoming and previous values. The branch reads the incoming text only when taken. A missing column then becomes blank. Skipping the branch keeps the previous value. For piped radio labels, verify the displayed wording as well as the saved choice IDs. Check any grading findings separately.

Check the question's `notes` for a single menu caption taken from the prompt or a
separately coded empty leaf displayed as `(blank)`. Test both a partial answer and
an explicit empty leaf when optional. Confirm the latter exports a code. With
`--include-archived-questions`, inspect `data.drill_down_templates`. Restore a
deleted tree only with supplied answer IDs and paths, parents first. For example,
`restore_drill_down(template, {"7": "East", "8": "East ~ Hill", "9": "East ~ Bay"})`
from `edsl.interop.qsf` builds a separate two-level survey. Keep it out of live flow.

The importer maps full flow-block shuffles (including nested static blocks) to
native block orders. Advanced question layouts with a single whole-block random
pool and one question per page can map to question shuffling and exact-count
sampling. Inspect `assignments` for the successful mappings and `diagnostics`
for unsupported settings. Unconfigured balanced allocation, mixed layouts, multiple sampling
pools, and unsafe dependencies still require review. Rehearse imported native
policies locally and inspect `randomization.planned_question_order` and
`randomization.exposure_events`. Check [execution support and exposure](randomization.md) before fielding.

Check for choices that must be selected alone and matrices with optional rows.
For human respondents, review `exclusive_options` and `optional` in the Humanize
schema before accepting the migration. These settings have no effect on model runs.

For nested samples, keep a child draw inside its parent alternative. Test
one respondent who reaches it and another who skips it. Check the saved
order and the `balanced_block_subset` receipts by `flow_id`. Only the
first respondent should affect the child counts. Refresh a selected page
and verify both the selected members and their order stay the same. A
uniform draw uses native block sampling and needs no count ledger.

A pick-one randomizer can select an ordered group that asks a question
and then branches on its answer. For example, draw one product, ask whether
the respondent has used it, then show the follow-up only for a Yes answer.
Keep the branch inside the group. A direct branch under the randomizer
instead determines eligibility before selection. Both answers count toward
the assigned product when balancing. If groups reuse a question, check
that the follow-up reads its own visit and that an early exit in an
unselected group cannot end the interview.

For a balanced pick-one draw with different eligibility rules, match
`data.allocations[].eligible_question` from `ep surveys import-qsf` to
`data.balanced_allocations[].eligible_question` from `ep surveys show`.
Inspect that answer in Results. A nonempty list should contain the reserved
alternative. An empty list should have no reservation. If all alternatives
share a predicate, check the common gate in `eligibility` instead. To build
the design from a brief, run
`ep skills show edsl-shared-state --reference references/eligible-randomizers.md`.

A branch may compare two earlier submitted numbers, including prices
collected in a previous shuffle. Both must come from unique earlier blocks.
A missing number fails even an inequality test. For a full shuffle, keep
each qualifying branch together. For a uniform draw of one with different
conditions, form the pool first and keep the selected group's inner
shuffle. Inspect `data.uniform_eligible_subsets` for the pool, draw and
original flow IDs. Test equal prices and an empty pool. To build this
design from a brief, run `ep skills show edsl-surveys --reference references/numeric-draws.md`.

For a uniform draw of several conditional blocks, put one branch around
each block directly under the randomizer. For example, ask which products
a respondent has tried and draw up to three of those products for follow-up.
EDSL evaluates the conditions at entry, uses saved random numbers to sample
without replacement and permutes the blocks with native block order.
The `uniform_eligible_subset` receipt identifies the eligible pool and sample.
If two products qualify, both appear. If none qualify, the survey continues
past the draw.

For an evenly presented subset, supply an allocation scope. Each candidate
can be a direct block or a single block gated by answers to earlier
questions. Evaluate eligibility before entry. The importer interprets the requested size as
a maximum. Confirm that showing every qualifying block when fewer qualify
matches the design. An empty pool skips the draw. Look for
`balanced_block_subset`, `eligible_question` and `allow_shortfall` in the
receipt. Rehearse a short pool and check later display rules against the
messages actually shown. To build this design from scratch, run
`ep skills show edsl-shared-state --reference references/eligible-block-samples.md`.

If the brief says “Evenly Present Elements”, first identify the unit being
balanced. For nested blocks, inspect both draws in `data.allocations`. For an
initial draw of literal field rows, check the ScenarioList attachment. A
uniform `--sample-size` limits how many blocks each person sees and keeps
no shared counts.

For conditional literal writes between or after pages in a pick-one group,
check `data.arm_writes` in the CLI receipt. Compare the field available at
each page with the final value. Check `data.inactive_essay_orders` against
the original single-answer prompts if they retain old form rows. Follow the
[nested randomizers example](nested-randomizers.md#check-values-recorded-after-a-nested-draw)
to verify each possible value and the skipped group.

For supported balanced block draws, including nested subsets, opt into
the EDSL reservation-count policy with `--allocation-scope STUDY_ID`. Supply
stable, nonempty text `respondent_id` agent traits. The machine allocates at entry,
counts each respondent once, and retains the choice across retries. It starts
with zero counts and does not import historical Qualtrics counts. Preserve the
saved Survey and its backend to resume; a fresh import creates a new ledger.
Inspect the receipt's `allocations`, the report's `assignments`, and
`ep results state --file results.ep`. Keep assignment, exposure, and completion
distinct. Translated conditional branches, including nested strata, retain
independent ledgers. Only reached branches allocate; the report records their
`eligibility`. The source predicates define the strata, and overlapping branches
may both allocate. Preserve original blocking answers on resume when strata
must be immutable: retry identity is per randomizer, so changed answers can
enter a different ledger. A balanced subset of disjoint literal writes can overwrite earlier root defaults.
Check `blank_defaults` in each `balanced_subset_writes` entry. An unselected
field with no other writer is blank. For a draw of two out of four flags,
verify two distinct flags are set, only their follow-ups appear and a refresh
preserves both selections. The shared-state allocator reserves each selected
element once per respondent.
A subsequent shuffle of branches can use their field predicates when exactly
the requested number are eligible for every respondent. Check the import
report for unresolved predicates and other subset shapes.

## Check a form with picture labels

Use grouped `QuestionFreeText` inputs for an item list with one text answer per
picture. Bind each file to a scenario field, then use its name in the Humanize
`prompt_content` image node and in the model prompt. Show the shared heading
only above the first human input. Supply missing files with `--graphic`.
Compare `data.form_images` and `data.archived_form_images` with the source
choice IDs and file versions. Enter different values in reverse order to test
the answer keys. Check a blank submission and any response reminder.

## Check limits in a mixed form

Use one `QuestionNumerical` per independently bounded field. Keep IDs
and names as text. Compare `data.form_bounds` with each original field ID,
including fields in a different display order. Test both endpoints, zero,
a value outside each bound, a skipped field and any response reminder.
Verify the spelling of a number piped into a later prompt. Check custom
messages separately. Flag disjunctions or calculated limits for review.
Only use a budget when the design enforces a total.

## Reuse answers after a shuffle

Check `data.recovered_form_references` for inferred form IDs. Compare the
original reference, replacement and matching question IDs to the source.
Run the shuffled blocks with different names in each field and change
one name before submitting again. For a side-by-side text field, use the
row, column and field keys with `table_entry` as shown in
`ep skills show edsl-surveys --reference references/answer-piping.md`.

A completed question shuffle can supply earlier answers to a later block, including individual fields of a shuffled form. Reorder the source forms and check that each reference still uses the same source question and field ID. Keep references between members of the same shuffle under review.

For a single-answer Likert matrix whose piped rows could render with identical text, inspect `ep surveys show`. When `item_labels` is present, a key such as `row_8` corresponds to source choice ID 8. Check the label in both the original and shuffled order. Try entering the same value twice and verify that two different ratings survive a save and reload. Rows with their own display logic and references to unresolved sources still need review.

## Verify references to question text

Search the QSF for `/QuestionText}`. Check a shuffled copy before and after
its source. Both must show the source stem, even when the question has no
answer. For image prompts, pass a `graphics` mapping of exact URL or library
ID to raster FileStore. Check that the returned ScenarioList travels with
the saved survey, and that both prompts use the same file. Inspect unresolved
dynamic references instead of assuming the value of an earlier answer.

An ordinary display rule can start a new page. Suppose a screening answer
opens a page asking about a product. Selecting “Yes” on that page reveals
a rating, and a low rating reveals a comment box. Keep the product question
and its live follow-ups together. When the screen skips that page, all three
questions should disappear. Test an edit to the screening answer and refresh
the page. A later page can use a choice already submitted at a page break.

For a matrix shown conditionally, test both a skipped matrix and an omitted
row. Neither should satisfy a comparison with a specific cell, including
`NotSelected`. For a prior slider tested with `Displayed`, check that leaving
it blank still counts as seeing the slider.

After `ep surveys import-qsf`, inspect `data.in_page_sources`. Each key
names a live follow-up and its value lists the questions that control it.
For example, `{"detail":["screen"],"reason":["screen","detail"]}` describes
two follow-ups on the same page. Check the exact choices and AND/OR logic
in `humanize_schema.survey.in_page_conditions` in the saved report.
Compare with `data.question_groups` and `data.rules` from `ep surveys show`.
Conditions that depend only on earlier submissions use page-entry rules.

For a same-page follow-up on a write-in choice, use group presentation
and an `in_page_conditions` entry such as
`{"why": {"source": "plans", "option": "Other", "operator": "write_in_selected"}}`.
This checks the selected option even if the respondent has entered text.
Use `write_in_not_selected` for its inverse on a source that stays visible.
Ordinary choices on the same question still use the usual choice conditions.
Check both changing the selection and editing its text.

When a quiz retries a missed question inside several alternatives, test
each assignment with a first success, a successful retry and two misses.
Go back and correct the first answer. A hidden retry must no longer count.
The [fare quiz](shuffled-follow-ups.md) includes runnable path checks.

For a cutoff on a single-line entry or static form field, check the field ID
in `ChoiceTextEntryValue/<id>`. Try 17, 18, a blank and nonnumeric text
for a “less than 18” branch. Only 17 should match. A skipped page must
also fail a negative test, even if an older answer is still present.

A later flow branch can compare the text typed into a single-choice option.
For example, if the answer is **Other: Denver**, a comparison of
`ChoiceTextEntryValue/5` with **Denver** succeeds when option 5 is **Other**.
The importer supports equality and substring tests, their inverses and the
source setting for ignoring case. Check a different option, a bare label
and a blank answer. All three have empty text for this comparison. For an
inline checkbox write-in, test whether the text is empty or filled. Review
dynamic comparison values and references to repeated questions separately.

### Keep the same picture across timed practice pages

For a standalone graphic in a QSF, supply the original PNG, JPEG, GIF,
WebP or BMP. Match the library ID and version. Omit `@2` for an
unversioned reference.

```sh
ep surveys import-qsf practice.qsf --graphic IM_boxes@2 boxes.bmp --output practice.ep
```

Check the scenario list in the report. Every use of that version should
reference one file field. Load the scenario list alongside the survey,
check each caption in the respondent view and compare the timer's page
group with the original page break. Check image support separately if
sending the same survey to a model.

### Keep a randomized stimulus and its routing field together

For a balanced QSF draw that assigns one of two pictures, a description
and a group code, supply both image files with the original library IDs.

```sh
ep surveys import-qsf stimulus.qsf --allocation-scope study --graphic IM_A red.png --graphic IM_B green.png --strict --output stimulus.ep
```

Read `data.allocations` and find the source flow ID. Check that
`prompt_fields` includes the picture and description keys and that the
group code belongs to the same allocation's `fields`. Keep the ScenarioList
from the import report for the files. A single scenario row can hold both
pictures. The saved allocation selects which one appears.

For a progress row with a randomized prize, put the fixed icons and all
possible prize pictures in the same ScenarioList. Use one saved allocation
for the last image, the formatted offer and the decision branch. Read any
earlier item draw from its saved answer when composing the disclosure.
Check `field_inputs` for that dependency. Rehearse each prize with each
item. Verify the icon order and the decision page, then check whether a
recipient declaration preserves incoming text when the arm omits an offer.

For a randomized rating scale, use the saved assignment to select both
anchors and the matching row wording. Keep original formatted field values
for branch comparisons. Compare the rendered plain labels against the
brief after decoding entities and removing bold tags. Try both directions,
submit each endpoint and verify the recorded row keys. If each passage
uses the same highlight, preview its question-specific CSS in Humanize.

Check any introductory display messages for additional images outside
the randomizer. Supply those library IDs too. Verify the column order,
pixel widths and row breaks of both fixed and assigned pictures.

Use two fresh respondent IDs on a new shared-state backend. Check each
picture, description and route against its original arm. Refresh each
attempt and check that the assignment and counts hold. If a file is
missing, obtain the original before retrying the import.

### Verify a choice code after shuffling

For a source prompt such as `Rating: [${q://QID1/SelectedChoicesRecode}]`,
check the choice ID and `recode` in the import report. Supply the **label**
as the answer. Keep the source and follow-up on separate pages in the same
ordered section when shuffling sections. For a source named `consent`
and follow-up named `feedback`, test both choices and a skipped source.

```sh
ep surveys preview-prompt rating.ep feedback --answers '{"consent":"Oui"}' --expect-text 'Rating: [007]'
ep surveys preview-prompt rating.ep feedback --answers '{"consent":"Non"}' --expect-text 'Rating: [-12]'
ep surveys preview-prompt rating.ep feedback --answers '{}' --expect-text 'Rating: []'
```

Use the codes from your own report. Never infer a code from display order.
If the table is incomplete or a shuffled sibling could appear first, inspect
the `PipedText` diagnostic before launch. Check for literal arithmetic such
as `$e{ q://QID1/SelectedChoicesRecode + 1 }` too. An imported individual
code does not establish that the survey's running total works.

### Random integers in prompts

An imported prompt such as `Code ${rand://int/100:999}` uses a hidden
`QuestionRandom` followed by a `QuestionCompute` with inclusive bounds.
Each occurrence has its own draw, even when the ranges match. A second visit
to a source block gets fresh names. Refreshing a saved page keeps its values.
To reuse the same number in several places, draw it once into an embedded
field and pipe that field into each prompt.

Inspect `report.assignments` for `kind="prompt_integer"`. Check both bounds
and any scale or offset. For example, `$e{${rand://int/1:9}*10}` produces
multiples of ten from 10 through 90. The importer recognizes literal integer
bounds and simple integer scaling in prompt text. Review other formulas,
randomized option labels and draws inside HTML attributes separately.

### Ask for a missing recipient value

A contact record may already contain a site code. If the field is empty,
the survey can ask for the code in a single text box, then copy the answer
into the same field. Look for `recipient_scenario_input` and
`conditional_piped_write` in the import report's `assignments`.
The latter's `condition_question` records entry into the branch.
Use the question named in its `fields` mapping to check the final value.

Reopen the survey and try a scenario with `site` set to `"001"` and one
without `site`. The first should bypass the prompt and retain all three
digits. The second should ask once and use the typed code for subsequent
routing and piping. Review any additional writers, validation or conditions
on the prompt separately.

### Contact fields without a declaration

When the survey asks for a missing contact value, test a supplied code such as
`001` and a row without a code. The importer can preserve a single text prompt
and copy inside a branch, or a separate prompt immediately before a copy
when both use the same empty-field test. Check that the supplied value skips
the prompt and the entered value controls later branches. An external service
with independent response fields still requires separate review.

For a completion followed by moderation and a fallback branch, inspect
`data.moderated_text`. Each entry identifies the prior answer, generated
field, source model, token limit, temperature and the exact `empty_field`
tested alongside the flag. That test can refer to an earlier response.
Compare both branches with the source before deployment.

The importer recognizes groups that call OpenAI's legacy completions API
with one text answer, check the returned text with OpenAI moderation, and
substitute literal text when flagged or empty. It discards request headers
and session identifiers. Keep the original QSF private. Importing makes
no model calls. [OpenAI retired text-davinci-003](https://developers.openai.com/api/docs/deprecations),
so the default package stops before generation. After reviewing participant
consent, model access, cost and changes in wording, reimport with
`--completion-model gpt-4o-mini` or `completion_model="gpt-4o-mini"` using
your approved chat model. The new model can produce different responses.

Use Humanize on Coopr with server-side credentials. The background step
sends the prompt and prior answer to OpenAI, then checks nonempty output
with [OpenAI moderation](https://developers.openai.com/api/docs/guides/moderation).
Only approved text or the fallback enters the response. A missing decision
stops the step. The batch survey runner cannot perform this check and
rejects these surveys before inference.

For a branch that checks an external service result, inspect
`data.service_inputs` from `ep surveys import-qsf`. Match each
`response_keys` entry to the provider result, then supply verified text in
the corresponding `scenario_fields` column. For example, if the mapping is
`{"eligible": "qsf_service_eligible"}`, put the provider's code in
`Scenario({"qsf_service_eligible": "0"})`. Preserve text codes. Use a trusted
row for each respondent and keep the column out of respondent-controlled
URL parameters. Rehearse both routes and a missing result. A missing or
non-text value stops the interview at the service step. Blank text also
stops the interview unless the field is listed in `allow_empty`. An
explicit empty string then takes the source's empty route. A stop alone
does not discard the response. Review recording and completion settings
before deployment.

A balanced pick-one draw can start each eligible branch with a different
provider lookup. For example, two providers can both return a field called
`title`. Check `allocation_question` and `alternative` in each
`data.service_inputs` entry against `data.allocations`. Supply the two
verified results in their separate `scenario_fields` columns. Only the
selected branch reads its columns. Reopen the attempt and check that the
same assignment and text return. A missing selected value stops the
interview after reservation. An ineligible respondent gets no reservation.

For a GET query whose parameters read embedded fields, supply the exact
text from the current `request_fields` in the corresponding
`expected_fields` columns. This includes field values chosen by a previous
draw. If a code changes, a response for the old code must stop the
interview. Trusted scenario inputs must be available for the attempt.
The importer sends no request.

When a lookup returns an exit code without the later stimulus, check
`skip_on_exit` in the receipt. The named exit branch can run without
those fields. Test a matching code, a continuing response with text,
and a continuing response missing that text.

For a flat JSON lookup, `request_fields` maps each input to the saved
question that holds its value at the service step. Supply that same text
in the corresponding `expected_fields` scenario column, alongside the
verified response. For example, if a code changes from `007` to `008`
during the survey, a response for `007` must stop there. Check exact text,
including leading zeros. This design requires a trusted result prepared
for that participant. If the provider must be called after an edit, arrange
that integration separately.

When `requires_session_ip_provider` is true, the provider must supply the
response for this attempt's IP address. Supply the derived text fields,
such as a country name and eligibility code. The importer does not send
the IP address or copy request credentials into the survey. Use
`presence_checks` to verify missing data stops before any empty route.

For location text, inspect `data.location_inputs` in the import response.
Region, city, postal code and area code can come from scenario columns.
For example, if Region maps to `qsf_location_region`, rehearse with
`{"qsf_location_region":"North"}` and `{}`. Missing or null values render
as empty text. Supply only approved values. EDSL never performs a location
lookup. An explicit copy of an address into a routed field can also require
an IPAddress column. A copied value is stored as a compute answer in Results.
Review access to those results before supplying identifiers. Country comparisons
use a separate country code input.

[Qualtrics supports contact fields](https://www.qualtrics.com/support/survey-platform/survey-module/survey-flow/standard-elements/embedded-data/) in prompts, display logic and branches even if Survey Flow omits their declaration. EDSL reads supported text columns at entry. Check `data.contact_inputs` from `ep surveys import-qsf` or find `contact_scenario_input` in the report. A missing value becomes empty text. The report retains a review warning because a field name may be a typo or require external data. The importer does not fetch a contact list or infer an alias.

For a `DontDisplaySurvey` limit, read the counter before showing any
questions. When every counter tests only immutable contact columns for
equality to nonempty values, an end-of-survey question skip can still
count. Inspect `data.completion_quotas[].contact_inputs` and supply exact
scenario keys. Trace the skip to `question_exit_record` and the ordinary
finish to `question`. They can share a step when there is no explicit
final stop. If you build this design in EDSL, place a separate guarded
record after an explicit stop and target it from the skip. Test a
matching row, a blank row and a fresh visit after closure on both paths.
Only ordinary completion should reach the final Flow redirect.

An automatic quota can refer to a field with no assignment in Survey Flow. Inspect `data.completion_quotas[].contact_inputs` for each affected counter. For example, a check for `region == 'East'` can read the exact `region` column from a ScenarioList. A missing column reads as empty text and cannot satisfy that equality. An old quota may refer to a deleted field. Confirm the source of each column before supplying values. Rehearse a matching row, a missing value and a second matching row after the quota fills. If the condition also requires a submitted answer, the check waits for that answer.

Use the exact field names in a ScenarioList. Test matching, nonmatching and missing rows, including timed pages where every question may be hidden. A page with no visible members records no timer. Check a later draw that pipes a field selected under the same branch condition on both the taken and skipped paths. Run `ep skills show edsl-surveys --reference references/contact-inputs.md` for a construction example.

### Display conditions that read embedded fields

If a participant's site controls a question directly, look for a
`recipient_scenario_input` assignment even when no flow branch mentions
the site. Supply the declared column in the attached ScenarioList. Rehearse
a matching site, a different site and a missing value. Ordinary text inputs
use empty text when missing. Check the external action report separately.
A fire-and-forget service with an explicit empty response map has no field
outputs. Importing its surrounding survey never calls the service.

Suppose only eligible participants draw a version from 1 through 2.
Check `data.inline_maps` and `data.archived_inline_maps` at two viewport
widths. The map can wrap below the text. A click at its center should
still return half the original width and height. Review both IDs for any
`deleted_choice_locator` in `data.inactive_branch_sources`. A deleted consent
choice cannot terminate an attempt. Confirm the consent flow before launch.

For distances or ratios, filter `data.field_calculations` to
`image_calculation`. Match each coordinate to its visit and check the
`skip_if` guard. Test a zero denominator, both thresholds and a retry that
changes the answer. See [image measurements](image-regions.md).

A Heat Map can require all configured clicks or a hit in any or every
listed region. The importer maps a single `ClickedIn` clause with a
consistent And or Or join. A reference to a missing region or a mixed
expression needs review. For a branch or display rule, submit the image
before evaluating the next page. Check both sides of each boundary.
Run `ep skills show edsl-surveys --reference references/image-regions.md`
for a working example. Coopr checks the original polygons on submission
and uses a generic retry message. Review custom validation wording separately.

For an `ENDOFBLOCK` exit before a shuffle, inspect the skip rules on the
remaining questions. A compiled exit can have a null destination because
the next page depends on the draw. For a conditional message, check that
only its saved `continued` response skips the retry. Rehearse both orders
with `ep skills show edsl-surveys --reference references/shuffle-exits.md`.

A root declaration can mix an independent integer draw with contact
columns. A later change to an unrelated column leaves the draw intact.
Inspect the `random_integer` entry in the report. Rehearse both sides of
each cutoff and any uncovered values. Run
`ep skills show edsl-surveys --reference references/integer-routes.md`
for a 3-to-1 split with shuffled pages.

A balanced treatment can copy a static text question into a passage,
including a flat numbered list. Check the original order of the list
and the displayed matrix scale for every arm. The importer requires
distinct column labels after substitution, including IDs for blank anchors.
To build this design from a brief, run
`ep skills show edsl-shared-state --reference references/treatment-scales.md`.
The example uses one reservation for the passage and the scale.

For a branch containing a declaration of independent integer draws,
inspect each `random_integer` assignment's `skip_if`, `draw` and `question`.
The same branch gate controls the random number and its conversion to an
integer. Test both versions and the path that skips the branch. Verify
that a refresh keeps the version and that a skipped participant sees
neither follow-up. Readers outside that branch still require review.

### Reassigning a field after a draw

A study can draw a site and then change it for respondents who qualify for
an exception. Each write gets its own computed question. The exception
checks its condition once at branch entry. When the respondent skips that
branch, the computed question forwards the previously assigned site.
A conditional draw can also follow an earlier branch assignment. A skipped
balanced draw leaves the allocation counts unchanged.

Check `report.assignments` in flow order. Verify both outcomes against the
last computed value, including a path where neither write ran. Repeated
literal defaults immediately before an unconditional pick-one that replaces
the field in every arm appear as `superseded_declaration`. Other writers,
including unanswered external inputs, can require review.

### Repeated choices on separate paths

Suppose two sites both ask the same color question. If a single-choice
answer assigns each respondent to at most one site, a later `Selected`
branch can test for red at either site. The importer checks the route
alongside each copy's answer. Choosing another site after going back
makes the old site's answer ineligible. A pick-one randomizer can also
establish that two placements are mutually exclusive.

Check the question crosswalk for each placement. Test both paths and
a respondent who reaches neither site. When both copies can be answered,
a later unqualified reference may be ambiguous. Review negative tests
separately because skipping a question and leaving it blank can differ.

## Check numeric fields after a random draw

Use `ep skills show edsl-surveys --reference references/sampled-thresholds.md`.
For each branch and display rule, trace the most recent value on both
paths. A skipped write should forward the previous amount. Check that
a missing amount fails the comparison, zero survives and equality reaches
the intended destination. When a score uses several slider rows,
compare `data.slider_row_scores[].row_inputs` with the original row IDs.
Rehearse one changed row at a time to check reversed scales and the divisor.

## Verify a balanced question bank

Run `ep skills show edsl-shared-state --reference references/balanced-question-samples.md`.
For a multi-question reservation in `data.sampled_page_shuffles`, match the
sample size to the number of subset slots and the companion permutation to
the entire bank. Check that each respondent sees exactly the reserved IDs
and that resuming reuses them. Rehearse both orders of the enclosing sections.
Multiple fixed timers on a randomized page should share a group and retain
distinct export keys. Check the advanced layout before counting page breaks.

## Verify a sampled slot beside a full shuffle

For `data.sampled_page_shuffles`, look up `companion_order` in the saved
question order. All members of that pool should appear once. Exactly one
entry from `alternatives` should appear at the sample position. A balanced
draw uses `question` and a uniform draw uses `draw`. Verify the fixed
positions, page limits and any timer on both paths. With a balanced
sample on a later page, leave before reaching that page and confirm the
counter is unchanged. See [page slots](page-slots.md) for a runnable build.

## Check the value at each branch

A panel column can be read at entry and overwritten later. Compare the
`recipient_scenario_input` and `literal_write` assignments for the same key.
Each has its own answer name. Test an incoming code containing the marker,
a code without it and a missing value. A later stamp must leave the earlier
decision intact. `Contains` checks a substring, so a target of `2` also
matches `12`.

When `data.panel_sections[].branch_flow_id` appears, inspect `skip_if`
and the balanced allocations before the panel. Provide the provider's
Boolean in `verified_field` and returned text under the generated keys
in `scenario_fields` and `conditional_columns`. Keep these inputs under
host control. Test a skipped branch with no result, a verified contact,
a rejection and a missing result on a reached branch. Only the skipped
branch should avoid the earlier reservations. A rejection skips protected
pages while a missing result stops the interview. Check that a skipped
recipient declaration preserves the earlier value and that each treatment
renders the expected text and topic order.

When `data.panel_sections[].exit_field` appears, the survey tests a
returned column before its recipient declaration. Attach trusted rows
using the exact keys in `verified_field` and `scenario_fields`. Try a
successful lookup with text, an empty column, a failed lookup with stale
text and a missing outcome. Only the first should continue beyond the
empty-field exit. Supply the inferred `prompt_inputs` as text and check
each conditional fragment on both paths. The external panel handles
identity, retries and retakes.

For a weekday branch, pass `--time-zone` to `ep surveys import-qsf` and
inspect `data.start_date`. Run `ep skills show edsl-human-survey --reference references/start-date.md`
for an example that exercises both dates.

## Put submitted text and pictures on a scale

Use `QuestionNumerical.scale_labels` to put an earlier response or a
scenario value at a slider endpoint. Ask the source on an earlier page.
Keep the numeric bounds fixed when the captions change. For example,
`scale_labels=["Never", "{{ scenario.often | verbatim }}"]` gives the
model the same two anchors as the respondent. Configure the Humanize
slider with the question's minimum, maximum and step.

After `ep surveys import-qsf`, inspect `data.slider_captions` for
dependencies and picture fields by position. A formatted caption keeps
its text fragments in `scale_labels` in reading order. Humanize stores
the matching layout and CSS. Save the schema with the survey. A line
break consumes one fragment. For pictures, include the scenario files
and check that each image stays above the right tick after a row shuffle.
The question text includes the files for model interviews.

Test zero, an entry like `003.50` and a revision on the preceding page.
For a reused item, inspect `data.archived_slider_captions`. Supply the
original embedded fields and use `scenario.qsf_QID5_entry` for a caption
that previously read the submitted text of QID5. An archived control
has no previous visit to read.

## Check choice items with no response slots

When a multiple-choice item has an explicit empty list and order, check
whether the author intended a display step. Use `SurveyMessage` for
instructions. A nonbreaking space can hold a place on a page. Keep it
in the page group and verify `data.spacers` in `ep surveys import-qsf`.
An empty set has only one order. Never drop an active validation rule
or a carry-forward list to make a spacer.

For instructions that vary by assignment, check `data.passage_fields`
and render every scenario. Keep substitutions in the message text.
Use scoped Humanize CSS for typography. For a picture next to a passage,
attach the file to the scenario and check its dimensions, float direction
and link target in the preview.

### Editable text defaults

To start a free-text answer with a value the respondent can correct, use
`initial_text` in that question's Humanize settings. Choose one source.
A `literal` holds fixed text, a `scenario` looks up the exact column in the
respondent's assigned scenario, and an `answer` reads an earlier submitted
text answer or scalar computation. For example, use the following settings
to ask for a participant code and then offer it for correction on a later page.

```json
{
  "questions": {
    "code": {"initial_text": {"source": "scenario", "value": "participant_id"}},
    "confirm_code": {"initial_text": {"source": "answer", "value": "code"}}
  }
}
```

Attach a ScenarioList with a string column named `participant_id` to preserve
leading zeros. Only use values the respondent is supposed to see. Initial
text is plain data. Missing values leave the input blank. Previously saved
edits, including a cleared field, take precedence. Numerical input boxes
also accept a literal decimal string such as `"0.50"`. Ordinary validation
applies on submission. The setting belongs to the human survey.

After `ep surveys import-qsf`, inspect `data.text_prefills`. A form's
original choice ID identifies the field even after reordering. Check a
route where the earlier page was skipped, edit a value and reopen the page.
Mixed expressions, unsupported sources and inconsistent row IDs retain a
`DefaultChoices` review. Recheck archived defaults before restoring a block.

### Audio and video in a prompt

To put a player between two instructions, include one exact marker such as
`[audio] [https://media.example.org/story.mp3]` in the question text. Use
a survey message or multiple-choice question. In its Humanize settings,
supply the same static HTTPS URL and media kind.

```json
{
  "questions": {
    "story": {
      "media_player": {
        "kind": "audio",
        "src": "https://media.example.org/story.mp3",
        "controls": true,
        "autoplay": false,
        "preload": "metadata"
      }
    }
  }
}
```

Use `video` in both places for a movie. Optional width and height are in
pixels. The marker stays in the model prompt. Humanize uses the configured
URL, so a link supplied by a respondent cannot select a different clip.
Keep the prompt as ordinary text with the marker and any surrounding
captions. Check browser playback after a click and with autoplay blocked.
When autoplay fails the player offers controls. A page timer continues to
measure time on the page even if playback fails.

In a static Loop & Merge block a display question can use one complete
HTTPS URL from a row as the source of an audio or video player. Use a
quoted `src` on a single `source` element. Empty cells and partial URLs
require review. Match `data.loop_media_players` to `data.media_players`
by question name and to `page_timers` in the saved report by flow ID, block and loop
row. Test two orders and confirm that each clip, rating and timer move
together. When two timers have the same export tag, Coopr includes the
row before the QID, as in `timing.3_QID12_PAGE_SUBMIT`. Different visits
to that same row retain individual measurements.

A complete shuffle can keep a screening question, its result fields and
its discard exit together even if an automatic quota still needs review.
The stop must explicitly discard the response and exclude it from
quota counts. Check the quota configuration before fielding. In a draft
with an unresolved draw, a later fixed block in one branch can also show
a choice submitted earlier in that branch. Verify the admission rule
separately. Missing controllers still need their original definitions.

Check `data.media_players` after importing a QSF. One HTML audio or video
element can use a static source. Qualtrics sometimes returns an HTML
redirect page for a media URL. Verify a direct destination with the same
file ID, then supply a JSON object mapping each old URL to its replacement
with `ep surveys import-qsf study.qsf -o study.ep --media-urls clips.json`
or pass that dictionary as `media_urls` to `import_qsf`. Import does not
fetch clips or run scripts. Review `data.video_editor_drafts` when the
saved draft differs. Test each playback URL in the participant browser.

For a standalone third-party player, first import without replacements.
Check each entry in `data.unresolved_video_players` against the active
question in the original QSF. Eligible responsive frames have explicit
controls and autoplay settings. For each approved replacement, copy
`data.video_bindings[QID].key` into `clips.json` as a property name and use
the direct HTTPS URL of a public MP4, WebM or OGV as its value. Omit query
strings and fragments. Reimport with `--media-urls clips.json`. Each key
identifies a question and its exact iframe. A changed frame needs a fresh
review. Keep the original QSF private. The saved report masks the raw frame.

Check `applied` for each binding and inspect `data.media_players`. Coopr
uses native video with a responsive 16:9 layout. It preserves autoplay,
controls and pointer restrictions. If the browser blocks autoplay on a
pointer-disabled clip, a separate Play video button starts it. Confirm
the clip, audio, captions and minimum page time on every shuffled visit.
Provider scripts, quality menus and tracking are omitted. An applied
binding confirms the substitution only. Playback still needs testing.

### Standalone video messages

For a standalone YouTube clip, use a `SurveyMessage` whose entire
`question_text` is `https://www.youtube-nocookie.com/embed/A1-b2_c3D4e`.
Replace the example ID with a real 11-character video ID. Put
`{"questions": {"clip": {"youtube_video": {}}}}` in the Humanize schema
for a message named `clip`. The optional Boolean settings `autoplay`,
`controls` and `rel` default to false, true and true. Browsers can block
autoplay. Humanize renders the player. Model runs receive the URL as text.

On QSF import, inspect `data.youtube_videos` in the CLI output. A standalone
display item can use a fixed ID or pipe a submitted text answer into the
ID slot of a supported embed. Coopr checks the resolved ID before loading
the player. A missing or invalid ID shows a message. Preview both routes
and confirm playback and third-party data sharing before fielding.
An optional multiple-choice item with zero choices can hold a single
`qmedia` YouTube embed. Check `data.youtube_videos` for autoplay, related
video and fullscreen settings. The imported message contains a YouTube
privacy-enhanced embed URL. The original plug-in markup is discarded.
Confirm that the page timer still applies to that message. A timer
measures time on the page and cannot establish how much video played.

A similar empty item can show a matrix recap. A
`ChoiceGroup/SelectedChoicesForAnswer` pipe lists row labels for the
specified column ID from a previously submitted matrix. To build one
directly, put a SurveyMessage on a later page and use
`{{ ratings.answer | matrix_rows_for("Keep", ["Oak", "Pine"]) | verbatim }}`
with the matrix name, column label and authored rows. Check the empty
list and change an earlier answer to verify that the list updates.

For legacy Flash players, the two video references must agree. The importer
discards the plugin markup. Mixed captions and unsupported parameters need
manual review.

For a timed clip, put a message in its own page group and attach the
timer to that group. In `youtube_video`, set `autoplay` to true and
`controls` to false for automatic playback without visible controls.
Set `disable_pointer` and `disable_keyboard` separately to prevent clicks
and keyboard input. To omit fullscreen permission use `allow_fullscreen`
set to false. The flags `hide_annotations` and `modest_branding` forward
the original player options. Verify playback in the target browser.
The timer measures time on the page and cannot confirm that a clip played.

A responsive player in an optional bipolar matrix with no rows can import
as a message. Check `data.matrix_displays` for `kind` equal to `video`.
The importer reads the active `QuestionText` and discards the wrapper CSS.
Review `data.video_editor_drafts` when a saved editor copy differs. Replace
every placeholder in `data.unresolved_video_players` before launch. Reopen
the survey and check that each shuffled clip keeps its own timer.

A single legacy YouTube embed can also become a player with fullscreen disabled.
`data.archived_video_urls` lists standalone YouTube and QuickTime references
in unused choice and display items. The archive retains a link with a media warning.
It never executes the iframe. Verify playback and supply an appropriate
player before restoring the item to a live study.

## Compare submitted numbers and save scores

To show feedback on three estimates, ask three `QuestionNumerical`
questions and place the feedback on the next page. Test both adjacent
pairs for a strict increase. Try a tie, zero, missing answers and a
return visit after changing the route. For imported comparisons between
two answers, EDSL checks the visibility and numerical value of each
operand. A missing operand makes even an inequality false. Use validated
single-line numbers or static numeric rows. Keep both sources before
the rule in every possible order.

A single Embedded Data step can save direct score totals, generate an
independent integer and declare a recipient input. Run `ep surveys import-qsf`
and inspect `data.score_draw_steps` for the saved question names. Test the
score cutoff twice with different draws. Changing a ticket number should
leave eligibility unchanged. Supply recipient values through the scenario.

## Check edits to a randomized block

Check `data.dependent_shuffles` for a submission boundary added around a
complete question shuffle. Compare `before` and `after` with the source IDs.
[Qualtrics question randomization](https://www.qualtrics.com/support/survey-platform/survey-module/block-options/question-randomization/)
overrides manual page breaks and skips. EDSL requires an earlier submission
to render an answer pipe or evaluate a warning. It splits the page only when
the export also has a break there and the pool stays on one side. Source
skips remain inactive. Compare the result with the original preview.

- For `answer_sources`, try a listed answer and a write-in. All shuffled
  follow-ups must show the same submitted value.
- For `display_source`, try both answers to the check. Verify any
  `appended_message` with the author. It is a conditional message missing
  from the saved slots that quotes the same question it tests.
- For a repeated question in separate routes, test each value of the routing
  field. A later negative test can use the current copy when the routes
  cover every possible value exactly once. Leave a stale answer on the
  previous route while testing an edit.

Check `data.recovered_question_orders` even after a strict import. For each
`block_id` and `flow_id`, use the original block elements and the report's
`assignments[].recovered_slots` to verify the edit.

- `empty_subset_slots` counts unused placeholders on a single page. Verify that the subset list is empty, no positive count is requested and every question is already fixed or in the full shuffle.
- A `removed_fixed_id` no longer occupies a fixed slot. A `removed_subset_id` leaves one live candidate for a draw of one.
- A `trashed_pool_id` was replaced by `replacement_id` in a full shuffle. The pair shares one export tag and question type. Compare their wording before combining historical responses.
- An `appended_sample_tail` is a final fixed question inferred from a parallel one-page sample. Verify the `witness_block`, the matching prompt, the response options and the suffix beginning at the sample slot. The reservation still chooses one of the original candidates.
- An `appended_fixed_id` was placed last using a parallel page in `witness_block`. Check its prompt, options and position. This placement is inferred.

For a `balanced_slot_sample` in `data.allocations`, inspect the ordered
reservation and the `offset`, `count`, `members` and `order` of each run.
Use `ep skills show edsl-surveys --reference references/page-slots.md`
for a worked split. Reopen both pages. A source ID should be visible
once at most. Count a reserved blank separately from a skipped copy.

When a screener gates each shuffled section, keep the section's integer
draws, balanced assignment and pages together. Match `shuffled_in` and
`section_flow_id` on the allocation to the outer order and source branch.
An alternative's `integer_fields` map points to computed answers. Match
each to the `random_integer` record for its range and skip rule. Verify that
a skipped section shows no pictures and makes no reservation. For each
eligible section compare both the selected wording and the picture to
the saved answers, then reopen the page. Review any field that another
section reads or overwrites.

For independently assigned sections, check `data.shuffled_treatments`.
Each `treatment_sections` entry maps an inner flow ID to the section
that moves with it. Match it to `data.allocations` for balanced draws.
Use a separate allocator for each reached draw and verify that an unchosen
branch makes no reservation. A trailing field with `fields_after_blocks`
must be computed after its page. Check the final value on both routes,
including when a later sibling is skipped.

Rehearse the inner and outer orders independently. To build moving pages
with a fixed ending, run `ep skills show edsl-surveys --reference references/fixed-section-endings.md`.
When a quiz allows retries, try skipping a retry after entering a value in
it. Confirm the old answer cannot trigger the next display condition.

## Verify nested shuffles and standalone sliders

When a shuffled branch starts with a screener and then shuffles its follow-ups, read the answer from that visit. For a new survey, give each treatment its own checkbox name. Keep its screener before the whole inner shuffle, group each follow-up with its timed display and response page, and use a skip rule on each dependent question. Selecting five traits out of fifteen should open exactly five follow-up blocks. Try two disjoint selections and check the order and the skipped timers. A reused screener in an unselected treatment must have no effect. Use the allocation ledger only for the outer balanced sample.

For picture captions, check the scenario files, displayed text and response keys independently. Only a unique fixed assignment can become static caption text. Test the actual page after import, including the response prompt following a timed image.

For an advanced shuffle inside a shuffled block, replay several order seeds
after reloading the survey. Check that fixed questions keep their positions
within the page and each live candidate appears once. Deleted placeholders
can remain in the export. Investigate any reference to another live block.
For a slider with formatted endpoints, check each saved `format.labels` entry
against the source in numeric label order. Verify the corresponding rule in
`survey.custom_css` under `.edsl-slider-caption-1`, `.edsl-slider-caption-2`
and so on. Alignment, color and size belong to that label alone. Preview a
narrow screen and check that both ends remain legible. Check the starting
thumb separately from any preselected response.

For a single slider with blank source labels, inspect `format.show_prompt`.
When false, the range is the screen reader label and model prompt. Verify the
surrounding stimulus, scale captions and initial position in group mode.

For a slider with an explicit alternative, check the saved numerical
question's `not_applicable_label` with `ep surveys show`. The source NA label
belongs beside the control. Only numbered labels belong on the axis.
Check that a required item accepts the string `"NA"` and a valid number,
and rejects blank input. Test 0 separately when the scale includes it.
Check downstream rules before using the value in totals or comparisons.
The importer leaves numeric pipes from these mixed answers for review.
For a [Qualtrics-compatible slider export](https://www.qualtrics.com/support/survey-platform/survey-module/editing-questions/question-types-guide/standard-content/slider/),
use `report.encode_slider_answers(result.answer)`. Inspect
`data.slider_alternatives` in the CLI receipt to see which rows map the
alternate answer to a blank. Keep the original responses for analysis.

For surveys with `AnonymizeResponse=Yes` in survey options, check
`data.anonymous_link_only` and deploy the Humanize companion on a public
browser link. Coopr keeps the answers without linking the signed-in account.
Login requirements, individual invitations, agent runs and Prolific attribution
are incompatible with this mode. Review answers, attachments, scenario data,
location and browser metadata for identifiers. Earlier records are unchanged.
A request made only at an exit still needs review. See
`ep skills show edsl-human-survey --reference references/anonymous-links.md`.

[Qualtrics disables thank-you emails](https://www.qualtrics.com/support/survey-platform/distributions-module/email-distribution/reminder-thank-emails/)
when survey-wide anonymization is on. The source can still have
`EmailThankYou` enabled on an ending. Inspect
`data.inactive_thank_you_emails` for the affected flow IDs. Keep the
on-screen closing message and test each path with an anonymous link.
Do not create an email callback for that switch. An exit-only request
to anonymize answers cannot establish this policy.

A multiple-choice item with no options can contain instructions. If the
stem is optional and has no dynamic choices, the importer can preserve a
scenario field or a submitted text answer in a `SurveyMessage`. The respondent
continues without selecting anything. For example, a message asking the
respondent to consider the assigned topic can read the same `topic` column
as the rest of the block. Reuse the attached ScenarioList and inspect
`data.passage_fields` for the live columns. Before restoring an archived
message, supply the columns in `data.archived_passage_fields`. Archived
messages have no prior answers. Required items, unbound live fields and
unresolved choice lists still need review.

For an illustrated reading or consent page, inspect `data.reading_passages`
and `data.archived_reading_passages`. These count links and inline pictures
per message. Check the actual destinations in the Humanize companion before
publishing. Static links support HTTP, HTTPS or a single mail address with
an optional subject. Coopr opens links in a separate tab. An image requires
a supplied raster in the scenario. Unavailable images, scripts, unknown
link attributes and embedded players need review. The CLI can report a
content note asking you to check the interpretation of a zero-choice item.

To build a reference from a brief, use a `SurveyMessage` with the article
title and URL in the question text. Give the Humanize question the following
`prompt_content` to place a labelled link before a diagram. Attach the
`diagram` file through the scenario and include its reference in the
message text for model interviews.

```json
["Read ", {"tag": "a", "href": "https://example.org/paper", "children": ["the study"]},
 {"tag": "br"}, {"tag": "img", "field": "diagram", "alt": "Study design", "width": 480}]
```

For discrete star ratings, `ep surveys import-qsf` reports each live row
and its maximum in `data.star_ratings`. Use `StarCount` even if the export
still lists a 0–100 slider. Each row becomes a numerical question with
whole answers from zero through that maximum and Humanize
`appearance="stars"`. A blank row has no rating. For a worked example, run
`ep skills show edsl-human-survey --reference references/star-ratings.md`.
Half-step and continuous stars need review.

For graphic scales, inspect the exported ticks. An eleven-tick thermometer
or dial maps to a numerical question from 0 through 10 with whole-number
responses. Test an untouched optional item, an explicit zero and a ten.
Check `data.vertical_ratings` and `data.archived_vertical_ratings` for
vertical scales. Confirm that the maximum is at the top and that the
ticks match the export. For an integer ladder or a stack of blocks run
`ep skills show edsl-human-survey --reference references/vertical-ratings.md`.

For a Likert matrix with one answer per row, distinguish statement order
from answer column order. Set `randomize_items=True` on `QuestionMatrix`
to shuffle rows. Put the question name in the survey’s `questions_to_randomize` list
for a full column shuffle, or call `survey.randomize_scale_direction(name)`
to keep the answer scale intact and draw forward or reverse. A row draw can
accompany either column policy. Check that each saved response still names
the original row and answer. Use `consistent=True` for one direction
across questions. Set `items_to_reverse` and `consistent_item_reversal=True`
on a grid to share this direction with a group of statement rows.
Matrices with position-specific cell text need separate handling.

When a follow-up depends on whether a text box was displayed, test both
arms with an empty answer. A single text box in a randomized block can
retain inactive choice labels in the QSF. For a whole-input display test
EDSL uses the path that showed the box. A test of a specific form field
still requires a matching field.

When a display condition compares a submitted single-line text response
to a numeric cutoff, use the same ordered comparison as a flow branch.
Check the boundary and both neighbors. Blank or nonnumeric responses fail
the comparison. Equality still compares text, so \`001\` differs from \`1\`.

For a practice image that requires exactly one click, use
`QuestionCheckBox` with `min_selections=1` and `max_selections=1`.
Attach the polygons in the question's Humanize `hot_spot` settings.
On the next page, test membership of the correct region label in the
submitted list. Try both a correct click and a wrong click. Exactly
one feedback message should appear.

On import, inspect `data.hot_spot_counts`. Qualtrics can store a rule
on a later picture that checks the count on an earlier one.
`source_id` names the picture being counted. EDSL accepts the reference
when a required earlier Hot Spot in a fixed sequence already enforces
that exact count. The later picture keeps its own limits. Check that
a multiple-selection task still allows several clicks. An ambiguous
source needs review. A library error message is preserved by ID and
Coopr uses its standard validation feedback.

With archived questions enabled, inspect `carry_forward_blocks` for
a deleted picture and its validation source. An empty deleted drop-down
can also appear in `input_templates`. Use `restore_input_rows` with
author-supplied option IDs and labels to build a separate question.
The importer leaves both deleted items out of the live flow.

For [Hot Spot](https://www.qualtrics.com/support/survey-platform/survey-module/editing-questions/question-types-guide/specialty-questions/hot-spot/)
items with on/off regions, supply the versioned raster in `graphics`. EDSL
uses a `QuestionCheckBox` with the source selection limits. Coopr overlays
the polygons on the scenario image and keeps the region names out of the
visible prompt. Convert a response back to source choice IDs with
`report.checkboxes[name].encode(answer)["selected"]`. Check the imported
image and region boundaries at both narrow and wide viewport sizes.
For On/Off grids, compare the source On IDs with
`report.humanize_schema["questions"][name].get("preselected_options", [])`.
EDSL maps the IDs to labels in choice order. Check the untouched answer,
then clear a checked region and resume. The saved selection should persist.
A custom rule requiring at least one On region on this question maps to
`min_selections=1` with the standard response error. Other custom
conditions and ambiguous shapes need review.

For Like/Dislike regions, each row of a `QuestionMatrix` represents one
polygon. Use `question_options=["Dislike", "Neutral", "Like"]` and
`neutral_option="Neutral"`. Set `min_non_neutral` and `max_non_neutral`
to count marked regions across both polarities. A saved answer includes
every region, including those left neutral. For example, with a maximum
of one, `{"West": "Like", "East": "Neutral"}` passes and marking East
as Dislike would exceed the limit.

For Highlight passages, check `data.text_highlights` and
`data.archived_text_highlights` separately. Match every word occurrence
and category to its original ID and verify the minimum and maximum.
Run `ep skills show edsl-surveys --reference references/text-highlights.md`
for an example that marks only the second occurrence of a word.

When a brief calls for a page of instructions followed by a Next button,
use a `SurveyMessage` and check the next page in each treatment. If a
response is required, provide an explicit question and its choices.
For imports, `data.navigation_messages` identifies empty multiple-choice
items with repeated next-page instructions and a matching optional
copy. Confirm the active wording, unused recodes and required flags.
Verify that no answer is inferred from advancing past a message.

For a single-answer Likert grid with picture rows, inspect
`data.matrix_row_content` and `data.archived_matrix_row_content`. Match
each `row_<id>` to its original choice ID and the scenario raster. Keep
image titles that reveal the expected answer out of respondent labels.
Test the saved order on refresh and compare the submitted keys. See
`ep skills show edsl-surveys --reference references/matrix-rows.md`.

For an On/Off Hot Spot, give each checkbox option one polygon and keep
the image dimensions in source pixels. Click each region and check the
source choice ID. If `data.hot_spot_labels` lists labels without regions,
compare `region_ids` and `labels_without_regions` with the original image.
The importer can retain the clickable prefix on an unreferenced question
without defaults or validation. Confirm that every intended target has
a polygon. For a picture question with illustrated answers, also check
the prompt picture in `prompt_content` and every option in `option_content`.

For QSF imports, inspect `data.region_ratings` and
`data.archived_region_ratings`. Each entry maps source region and
answer IDs to the row and option names. Keep the supplied graphic and
the matching `hot_spot` settings. Preview a click, a second click on
the same region and a third to clear it. Then resume the survey and
check the saved answer. A custom count of Neutral answers needs
separate review, as do nonstandard defaults and missing polygons.

For a standalone library graphic with a formatted caption, supply the raster
as a `FileStore` keyed by the image ID and version, for example
`graphics={("IM_abc", "2"): image}`. Keep the returned ScenarioList and Humanize
schema with the survey. When the caption needs structured formatting, the
schema pairs `prompt_content` with `show_prompt_image=True`. Check that the
caption appears once above the correct image, including after a refresh.
The native message retains plain text and the scenario image reference.

A graphic caption can itself contain images. Supply every inline picture by
Qualtrics library ID or exact source URL. For example, use
`--graphic IM_detail detail.png --graphic IM_map@2 map.png` when a detail
appears before a versioned map. EDSL reads the local files. Keep each
`img` node in `prompt_content` bound to its scenario field. Use
`show_prompt_image` only for a separate image after the caption. Check
that each picture appears once per authored occurrence, in order, with its
alternative text and dimensions. Simple captions can also show a previously
computed number, such as a participant ID above a QR code. Keep that answer
reference in the native message so the respondent sees the assigned value.

When `data.graphic_file_references` lists a QID, supply the raster
under `graphic_id` and inspect the separate `file_id`. The importer
infers a graphic with a caption and records the other reference for
review. Verify whether the author intended a download. Preview each
treatment, check the actual image and caption against the source and
confirm any page timer is attached to that visit. Keep `editor_draft`
out of respondent text. Before reusing an archived graphic, check
`inactive_caption_link` for a broken destination preserved as metadata.

For a standalone document in a graphic-only display, supply the original
DOCX or PDF under its `F_` library ID. For example, run
`ep surveys import-qsf study.qsf --output study.ep --graphic F_notes notes.docx --include-archived-questions`.
In Python, pass `graphics={"F_notes": FileStore("notes.docx", extracted_text="")}`.
The importer reads local files. The CLI lists the source ID, scenario
field and suffix in `data.library_documents` or `data.archived_library_documents`.
Use the ScenarioList from the corresponding bank. Coopr displays a PDF
inline and offers a download for a Word document.

For a new design, use a `SurveyMessage` with a file reference such as
`Read the notes before continuing. {{ scenario.notes }}` and supply a
`FileStore` in the `notes` scenario column. Check the original bytes
after saving and reopening the scenario list. Confirm the file link
works in a respondent preview.

An archived graphic can contain a picture only in its disabled editor
box. The archive preserves that picture separately from the live survey.
Check `GraphicSource` diagnostics before reusing the message. If an
older copy of the passage differs, the archive uses `QuestionText` for
the prompt and retains the alternate text in the source metadata.

A library image can have a different caption in each language. On
`DB/GRB` displays with a visible text box, the importer uses the QSF's
primary language. Check `data.graphic_caption_languages` in the CLI
receipt for the codes, question names and scenario fields. The JSON
report retains each original caption under
`questions[].graphic_caption_languages.texts`.

To prepare the French captions for review, use the code shown in the
receipt and keep the same image attachment.

```python
french = report.with_graphic_caption_language("FR")
survey = french.survey
schema = french.humanize_schema
images = french.scenario_list
```

This returns a copy and changes only the translated graphic captions.
Other survey text stays in its original language. The code must exist
on every translated graphic in the selected survey. For deleted items,
call the same method on `report.archived_questions` and check
`data.archived_graphic_caption_languages`. Review heading sizes, line
breaks and right-to-left text before fielding. An alternate image, a
dynamic expression or active HTML in a translation needs review.

For unused or deleted graphics, inspect `archived_questions.questions[].graphic_source`
before restoring a message. The archive keeps the original caption settings
and any secondary file ID. A secondary file ID is a reference only. Confirm
its purpose and the intended caption visibility before putting the item on
a live page. Ambiguous live settings still require review.

An unused graphic template can have a text box (`GRB` with `WTXB`) and no image reference. The archive keeps that caption as a `SurveyMessage`, including editor placeholder text. Check its source location and any Humanize styling before reusing it. A configured graphic still needs the source file. This archive rule never turns a live image into a text-only question.

A leading randomizer that assigns embedded fields can select a scenario
row. Check `data.scenario_attachment.randomizer_flow_id` and `method` in
the receipt. Find the matching `scenario_list` assignment in the report
and verify the field mapping. A fixed scenario with an image or constant
alone has no randomizer ID. Only shared-state draws have state IDs.

Compare the original flow with `data.after_end_flow_ids` in the import
receipt. A supported unconditional root stop prevents later draws and
field writes from running. Check that the stop marker in `flow_endings`
is last and has no skip condition. For a branch exit, rehearse the other
route and verify that any later allocations on that route still occur.

For a follow-up survey linked to a panel, read `data.panel_lookups`
and match each `flow_id` to a `panel_lookup` in the report. Confirm where
the declaration sits using `declaration_placement`. A `following` declaration
must immediately follow the lookup. An `enclosing` panel checks the row
before the first question. Match `declaration_flow_id` and all later
`recipient_scenario_input` assignments to the columns on the same matched
row. Use the literal column name, including spaces. Rehearse a
verified record from each route and a record with the verification flag
absent. The absent case must stop before any returned field is read.
Confirm that a literal period and a blank route as intended. Keep the
`Authenticator` finding open until the study operator supplies external
identity verification and the corresponding scenario row. Never collect
the verification flag from a survey answer or a URL parameter.

For `data.panel_sections`, use the trusted provider's final Boolean
`verified_field`. Check three routes. True permits the protected section
and applies any `scenario_fields` replacements. False preserves earlier
values and resumes on the next public page, or ends for a terminal
section. Missing or malformed outcomes stop at the check. Inspect
`previous_fields` and `fields` for the two versions. Leave retries and
retakes to the provider. A test scenario can exercise the route locally.

For a branch that shuffles assignments to the same field, read the last
ID in `write_order` and compare it to the corresponding row in `writes`.
Check that a skipped literal assignment preserves this value. In an
automatically paginated block, inspect a timer's `standalone_message`
against the source page size before moving a timer to an adjacent page.

Verify the source prompts in archived blocks separately from live pages.

## Check a location map

Read `data.location_maps` from `ep surveys import-qsf`. Compare the original
`RG|` and `MET|` keys against `regions` and `metro_codes`. A US match in
either list is inside. Preserve the direction of `Is` or `IsNot` when
checking a screen. For a local simulation supply a Boolean for each
`field`, even if no prompt mentions the column. Run the same saved survey
with both values. Check the message and termination as well as the next
question. For browser deployment, run
`ep skills show edsl-human-survey --reference references/location-maps.md`.

## Verify country screening

For a country name substring, inspect `data.country_name_checks` and
`data.archived_country_name_checks`. Test a longer label containing the
literal, one without it and an unavailable observation. In EDSL pass
the matching Boolean, its opposite and `None` through the field in
each record. For `DoesNotContain` show the notice only for false.
Use a trusted label with matching case for live Humanize attempts.
Verify that reopening the attempt preserves the decision.

When a branch reads a field assigned from `${loc://CountryName}` or
`${loc://CountryCode}`, check `country_branch_fields` in the import receipt.
It maps each supported field to its original location operand. For example,
a branch testing whether `residence` differs from “United States” uses the
country provider if an earlier top-level assignment copies the country name
to `residence` exactly once. Supply the two-letter code in `country_code_field`
for a simulation. Check any `EmbeddedData` findings for exports or other uses
of the raw location value separately.

Check `data.country_code_replacements` for a direct survey exit such as
`CountryCode EqualTo REPLACELATER`. The literal can never match Coopr's
two-letter country code or its blank value for an unknown country. EDSL
keeps the ending, skips it without requesting a country provider and reports
`UnreachableCountryExit`. Strict import rejects this draft. Confirm which
country, if any, should **end** the survey before fielding.

To correct the test, copy the entry keyed by branch ID, keep `survey_id`,
`end_flow_id` and `literal`, and set `replacement_code` to a confirmed
uppercase ISO alpha-2 code. Pass the mapping as `--country-code-replacements
confirmed.json` or `import_qsf(source, country_code_replacements=confirmed)`.
Omit unconfirmed entries. Test a match, a different country and an unknown
location through the trusted country provider. This correction applies only
to a single equality on a root branch with one exit and a static uppercase
token of 3–32 letters. Two-letter unknowns, nested or combined tests and
other actions still need review.

If `report.country_code_field` is set, keep the Humanize schema and check the Coopr country provider before collecting responses. Replay the branch with the expected two-letter code, another code and a blank value in that scenario field. Check both the first page and resume. Unknown country data should never trigger a foreign-country exclusion by itself. Check untranslated names separately.

## Verify assignments across draws

- When a literal default precedes a pick-one draw, check the initial and updated names in `assignments`. Try a skipped draw and each eligible arm. Confirm that the skipped path retains the default and consumes no allocation.
- When rounds draw from independent pools, group `distinct_round` entries by `state_id`. Check that identical pools share a ledger and disjoint pools have separate ledgers. Shuffle the round order and reverse the alternative order within one round. Verify that a topic is never repeated, including after refresh.
- Check the `round_completion` fields after the draw. A topic gated by a “not seen” test starts blank if no other assignment supplies its value. Only selected topics receive the authored marker.

- Replay a branch before and after a repeated root assignment. Verify the field names in `report.assignments` and retain diagnostics for unsupported neighboring calculations. For a stale arm label, test both equality and inequality against the actual assigned values.

## Verify carried choices and text lookups

- For a form that names checkbox grid columns, inspect `data.matrix_column_keys` and the [form-driven grid example](conditional-matrix-rows.md). Check two identical entries, clear one and confirm that the other keeps its answer key. For filtered rating rows, test missing cells as well as both selected and unselected answers.
- For a checkbox grid with “None of these”, set `exclusive_options=["None of these"]` on `QuestionCheckboxMatrix`. On import check `data.exclusive_matrix_options`. Test a single exclusive check, switching back to an ordinary column and a second row with two checks.
- For a single choice carried into a later radio question, compare `selected_choice_source` with the source on that visit. Try a blank, a one-character option and a label with leading zeros. See [answer piping](answer-piping.md#confirm-one-selection).
- For a [favorite after a write-in](answer-piping.md#pick-a-favorite-from-a-checkbox-with-other), check `answer_piping_questions` and verify the options contain the selected labels without typed details. A checkbox followed by a radio question may need an implicit page break.
- For a checkbox that narrows an earlier selection, submit zero, one and several options. Verify that an empty list skips the follow-up. Check shuffled labels on refresh and change the selection on the next loop row to detect leakage.
- For a single favorite or a required drag ranking, run `ep skills show edsl-surveys --reference references/answer-piping.md`. Reopen the survey and verify the ranking contains exactly the selected labels. Check `x`-prefixed IDs against the source choice bank.
- For `carried_slider_rows`, compare the complete source list with the target rows. Check each target starting position and supply the listed archive scenario fields.
- For a deleted follow-up or a pair from an unused standard block, inspect `report.archived_questions.carry_forward_blocks[qid]` separately. Keep its own survey, scenarios and Humanize settings together. If the source has a controller, try both routes. Check that the live flow still omits the archived QID.
- Replay a later branch with the source sampled in and out. For a choice, test the target, another option and a visible blank. A skipped question must never satisfy a negative selection test. For a message, verify the saved `continued` acknowledgement after refresh. Check draw and display diagnostics independently of branch translation.
- When a balanced arm copies a previous rating, give each topic a different answer and verify the topic and rating together. Test both arms, skipped input and resume. Inspect `field_inputs`, check the original choice IDs against `RecodeValues` and preserve leading zeros. Review external services separately even if all branches translate.
- Attach the imported scenario list when testing an embedded-field lookup. Supply recipient fields used only as search terms in the scenario too. Try an exact match, a substring, a different case, a blank and a skipped answer. Both containment tests require nonempty input. Use synthetic examples when recording results.

## Verify Loop & Merge and completion quotas

For a full shuffle of sections ending the survey, inspect
`data.exit_writes[].group_flow_id`. Match each literal code to the
corresponding `fields` column and `exit_flow_id`. Draw plans until each
section has appeared first. On each path, verify that its code precedes
the first page, the stop follows the last page and no sibling code is set.
If you need equal exposure across respondents when authoring a new study,
use a balanced pick-one draw with shared state.

For an attention check in a shuffled group, match `data.exit_writes` to
the report's `flow_endings` by `exit_flow_id`. Try an incorrect answer in
both orders. Only the first failed check should record a reason. Also try
a passing answer and a skipped group. See the entry quota rehearsal (`ep skills show edsl-shared-state --reference references/completion-quotas.md`).

When a quota closes the survey to new respondents (`DontDisplaySurvey`), verify `data.entry_quota` and the first read before opening an attempt. Count qualifying completions only. Test that an existing attempt can finish after closure. Load the construction example with `ep skills show edsl-shared-state --reference references/completion-quotas.md`.

When branches set segment codes, match each quota check to the field
assignment in `checks[].after`. Test numeric boundaries and whether a
speed screen at exactly the limit counts. The import receipt gives the
attempt clock in `data.elapsed_seconds_field`. If `data.inferred_duration_screens`
has entries, flag each original operand, comparison and exit for confirmation.
The draft uses the declared clock for an isolated letter swap in a speeder
screen. A matching exit discards the response. Check that no quotas increment
on the excluded side, then check a passing time. Inspect `review_redirect`
on quota plans before configuring panel destinations.

For a quota and a jump on the same submitted page, compare
`data.deferred_jumps[].after_check` with the order of the hidden
checks and stops. A full automatic quota must stop the respondent
before the jump. Rehearse a choice on page one and a numerical
threshold on page two with the first page matched, unmatched and
skipping the second page. Run
`ep skills show edsl-shared-state --reference references/multi-page-quotas.md`.

For automatic quota exits, check `EndCurrentSurvey` even when Survey Flow has no explicit branch. Supply `--allocation-scope`, inspect `data.completion_quotas` and run `ep skills show edsl-shared-state --reference references/completion-quotas.md`. Verify the correct last submitted page, the full-counter stop and whether over-quota completions should increment the count.

- When a prompt reuses a [name from the same visit](visit-pipes.md), check for a page break and test each order with distinct names. For a required two-option question whose selected and unselected labels appear in later choices, try both answers and verify the labels swap while their price suffixes stay put.
- For grouped draws with fields, check `data.allocations` and `data.recipient_inputs`. Keep the whole recipient label, including spaces or a literal equals sign. Check a skipped draw against the initial code. See [assigned block fields](assigned-block-fields.md).
- For conversation histories, inspect `data.recovered_entry_pipes` for `kind="transcript"`. Compare each missing `referenced_id` with `local_id` and check the later pages in `witness_ids` before launch. In a new design, give each path its own input name. Test the recap with a stale reply in the other path, then clear the active answer. See `references/visit-pipes.md`.
- Check `data.recovered_entry_pipes` for inferred answers in copied alternatives. Confirm the local entry, the saved draft and the matching entry in the other arm. When building from a brief, put a page break before each follow-up and pipe the local entry by name. Test with different answers in the two arms, then leave the local answer blank and verify that no text leaks from the other arm.
- Inspect `data.loop_rows[].recovered_loop_tests` for a current-row condition inferred from a copied block. Check the witness question, the mutually exclusive draw and every cell. If `article_change` is true, verify the first-column wording. When building the design from a brief, use each alternative's own block and row IDs. Draw the row order and its within-page question shuffles independently. Test that the follow-up tracks the row ID even when that row is shown first or last. Refresh the page and compare both orders.
- For each `loop_rows` assignment, compare source row IDs and fields with the expanded prompts. Identify a response by `flow_id`, `block_id`, `loop_row` and `qid`. Use `edsl_names` to find its columns. The export tag and screen position can each repeat. Check both branch orders, current-row rules and page timers after resume. Missing or duplicate placement IDs on a reused block need review.
- If a later branch or display rule names a row, check `LoopAndMergeLoops` and the row prefix in `LeftOperand` against the same source ID. Test the row first, last and sampled out. Check that another row with the same answer cannot trigger the follow-up. For a sampled loop read `selection_question` when present. Replay after refresh. Keep all-row predicates and ambiguous visits under review.
- For an “any iteration” selection, try no matches, one early match and one late match. Skip or sample out the matching row and check that it no longer triggers the follow-up. Inside a fixed loop, only answers through the current row count. Inspect copied one-row blocks for stale block IDs and verify the referenced question occurs only there.
- For numbered feedback, use the source row key even after a shuffle. Inspect `data.loop_rows[].first_visit_ranges`, `data.loop_feedback` and `data.loop_prompt_fields`. Try different first rows and distinct decimal strings, then refresh. Verify both bounds, the original raster and the exact saved prompt. Confirm every `recovered_operand` with its witness. For a required any-visit check, a valid first response satisfies the rule on later visits. Use `QuestionFreeText(numeric_range={"gt": "0", "lte": "39", "enabled": "{{ run.block_positions['photos']['photo_25'] == 1 }}"}, ...)` with the actual order and row names. Keep each entry required.
- For a bounded numeric retry, inspect `data.loop_rows[].retry`. Try immediate success, one wrong entry per attempt, final success and exhaustion. Verify the success message appears once on a match and never on exhaustion. Check the next block after both exits. If `referenced_block` appears, confirm the copied gate points to the local success message before deployment.
- For loop images, supply original raster files by exact URL or Qualtrics image ID. If the prompt ends its library URL with `?IM=${lm://Field/1}`, pass `--graphic IM_cup cup.png` for a row whose first cell is `IM_cup`. Repeat for all IDs. For an unused timed loop, test the separate survey and scenarios in `archived_questions.timed_blocks`. Compare image order, repeated uses and option values with the source. Check a saved draw after refresh and keep the survey’s attached scenarios.
- For multiple-choice labels that use earlier answers through a loop field, match form fields by source choice ID. Test distinct entries, identical entries and a blank. Verify the rendered options in source order and the saved answer after refresh. For single-choice items with `data.choice_keys`, use the [key and label check](shuffled-choice-labels.md). Keep conditions that still compare dynamic labels under review.
- For `EnteredChoicesTextEntry`, match each form choice ID to the same `loop_row`. Leave a gap between two identical names. Check that each name gets a separate follow-up and each form label uses its own slot. Clear the first name and confirm that the other visit retains its original ID.
- For a [sample drawn from earlier selections](eligible-loop-sample.md), inspect the answer named by `selection_question`. It holds the ordered IDs that qualified and were sampled. Test zero, fewer than requested and more than requested. For static draws compare the selected blocks directly. See [Repeated survey blocks and eligibility](repeated-blocks.md).
- For quota reassignment, compare the original reservation with the final field used for routing and completion. In `data.completion_quotas`, check `nonmatching_endings` for stops before a match is possible and `record_only` for a counter that no branch reads. Run `ep skills show edsl-shared-state --reference references/quota-fallback.md` for a rehearsal.
- For a completion quota, opt into `allocation_scope` and inspect `report.quotas`. Verify the branch checks and the final recording step, including which early exits are excluded. Reuse the saved survey and storage with stable respondent IDs. The count starts at zero. Concurrent participants can pass the last check together. Use an atomic admission quota when a hard cap at entry is required.

## Checkbox grids with pictures or text in individual cells

For a Profile matrix, compare `data.profile_checkboxes` and
`data.archived_profile_checkboxes` to the QSF row and column IDs. Supply
each original raster once with `--graphic ID FILE`. Keep its ScenarioList
with the corresponding survey. Check a repeated picture in two locations,
clear one and reopen the page. The other selection should remain on the
same source row and column even if both axes shuffle.

From a brief, build a `QuestionCheckboxMatrix` with unique row and column
keys. In `cell_content[row][column]` put a list of literal strings and
picture references such as `{"field": "symbol", "width": 18, "height": 55}`.
Use blank `column_labels` for an unheaded grid and attach a scenario with
the symbol FileStore. Use `randomize_items=True` for rows and
`Survey(..., questions_to_randomize=["marks"])` for columns.

For a practice task that requires exactly the two matching symbols,
add `exact_selections={"upper": ["left"], "lower": ["right"]}` to
`QuestionCheckboxMatrix` with those row and column keys. Name every
row and use an empty list for a row with no matches. The key travels
to the browser. Keep it out of the prompt and reserve it for practice.
Check the correct set, a missed cell and a wrong cell after both axes
shuffle. A QSF must test every cell once with a single conjunction.
Inspect `profile_message` for a library reference before fielding.

A prompt that controls a later grid may be between two hidden timers.
For a submitted follow-up, check whether both timers precede the
implicit page break. Keep both source keys on that page, then exercise
both answer paths and check that neither timer follows the grid.

When the brief calls for nine equally likely prompts and an equal
chance of seeing none, put a single `QuestionRandom` before the page.
Use ten equal intervals and skip each prompt outside its own interval.
Leave one interval with all nine skipped. Reuse the stored draw when
the page reopens. Check the midpoint of every interval. The importer
uses this design for a pick-one block containing nine prompts and
one passive timer. Inspect `data.inactive_timer_draws` for the timer
ID, the empty alternative and the retained metric names. There is no
page measurement on that path.

## Pick, Group, & Rank with library pictures

Supply the original files with repeated `--graphic IM_id@version path`
arguments. Inspect `choice_images` in the CLI response and keep the
scenario list from the report. Match answer keys to original IDs in
`group_ranks`. Keep library titles private and check both orders after a
shuffle. A single-group rank equality can route on first place. Review
ambiguous ranks across groups and pictures embedded in choice HTML.
Run `ep skills show edsl-surveys --reference references/image-cards.md`
to build the equivalent survey from a brief.

For picture-only HTML card labels, map the exact image URL to a local file
using `--graphic URL FILE`. Repeated graphics share a scenario field and
retain distinct choice IDs. Check both the draggable deck and any arm
that shows preset bundles. If a follow-up tests whether a message on the
same page was displayed, verify its visibility after changing the earlier
choice. A message governed by a submitted answer has a fixed visibility
rule for the visit. A message that reacts to live input needs a live rule.

## Picture options

Supply each raster original with `--graphic IM_example photo.png` for a library
choice or `--graphic 'https://example.org/photo.png' photo.png` for an inline
image. The importer never retrieves these URLs. It binds complete static
pools to scenario files and keeps each source ID as an answer key. Check
`data.option_content` and `data.choice_keys` in the import response.

A picture caption can include `${q://QID1/ChoiceTextEntryValue}` when
QID1 supplies an earlier numerical answer. Check `data.numeric_option_answers`
for the source names in each caption, grouped by question and stable choice
key. The importer reads passive borderless layout tables in row order.
It preserves the image dimensions and the sequence of labels and amounts.
It does not reproduce table geometry. Test a zero bid, a tie, and an edit
after going back. Missing files, unsupported markup and unresolved
references leave the pool in review.

Review Media diagnostics for missing files or unsupported markup. Inspect
the question stem separately for video and other stimuli.

Run `ep skills show edsl-surveys --reference references/picture-options.md`
to build and rehearse a draw without a QSF.

## Drawing pads

`Draw` with selector `Signature` becomes a blank freehand `QuestionDrawing`.
The prompt determines whether a person draws a graph or signs. Humanize
carries the size, background hint and required response flag. The default
when the hint flag is absent is off. A hint is display text only.
Custom validation and background images require review. The response
contains ordered strokes that can be rendered with `render_drawing`.
Run `ep skills show edsl-surveys --reference references/drawing.md`.
