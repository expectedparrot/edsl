# QSF import and native feature gaps

The importer follows block references in the survey flow, retains original choice IDs and recodes in the normalized source, and records a question mapping per visit to a block. Inspect the import report before executing a draft. A survey with unresolved flow, media or input validation can still contain useful individual questions. The migration checklist tracks the outstanding cases. [EDSL #2842](https://github.com/expectedparrot/edsl/issues/2842)

## Conceptual reproducibility

Start with the study design. What can participants see, how are treatments
assigned, which answers can they submit, and how do those answers affect
later questions and recorded outcomes? Preserve these behaviors even when
EDSL uses different controls or stores the results differently.

- Express the design with existing questions, survey rules and randomization
  whenever possible. Keep source IDs, export tags and editor recovery logic
  in the importer and its report.
- For a new EDSL capability, show how a researcher would use it from scratch
  without a QSF file. Test that native example independently of the importer.
- When a translation changes a participant's choices or the meaning of the
  data, describe the difference in the import report. A researcher can then
  decide whether the draft is suitable for the study.

For example, a number between two inclusive bounds maps to
`QuestionNumerical`. A repeated text entry that must pass a numeric check
only on the first visit poses a different problem. Applying the bounds on
every visit would change which later answers are accepted. The importer
preserves the text and reports the missing first-visit check. To assess
that difference, try an out-of-range answer first and then after a valid
entry, including when the row order changes.

## Repeated IDs in a fixed choice order

A single-answer question can list the same ID twice in succession. When
each distinct ID has one plain choice and one unique response code, the
importer offers that answer once. The source keeps the original order.
Inspect `report.repeated_choice_ids[qid]` for `source_order`, `choice_ids`
and `recode_values`. Use the question ID to distinguish an archived draft
from a live replacement with the same export tag. Confirm the recovered
order before launch. The mapping preserves gaps in the codes. A separated repeat, an active shuffle or incomplete recodes
still need review.

## Author-confirmed choice layouts

When a QSF declares advanced randomization but omits the layout, inspect
`import_qsf(data).choice_layouts`. The map covers complete static choice
banks with at least two IDs. It can include unused definitions. Each entry
has the original `choice_ids` in order and a null `randomization` value.
Supply confirmed entries through `import_qsf(data, choice_layouts=orders)`,
`Survey.from_qsf(data, choice_layouts=orders)` or `--choice-layouts` on
`ep surveys import-qsf`.

### Matching response scales in shuffled groups

When no layout or rank file is supplied, the importer looks for two
patterns in live blocks that shuffle all questions after fixed instructions.

- `repeated_matrices` requires four or more copies of an entire group of
  at least three matching Likert matrices. All other matrices in those
  groups must have explicit fixed row order.
- `numbered_scale` requires at least five horizontal single-choice questions
  with the same response scale. The five or more labels must visibly start
  with their consecutive positions. All other items must use fixed order.
  Reverse scoring changes numerical codes independently of display order.

Inspect `data.order_evidence[qid].witnesses` and
`data.proposed_choice_layouts[qid]` in the CLI receipt. The proposal keeps
the source row or option order and preserves the shuffle of whole questions.
The original advanced layout could have been different. For a draft inference in one flow draw, also
inspect `data.inferred_matrix_orders`. Verify the design, then pass only confirmed
entries with `--choice-layouts`. In Python inspect `report.order_evidence`
and `report.proposed_choice_layouts` before using `choice_layouts=`.

### Reviewing inferred shuffles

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

### Reviewing a display-order export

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

A saved `ConsistentScaleReversal` switch alone cannot tell you the
order. For a matrix or multiple-choice question with that switch set,
a confirmed full shuffle can use
`{"Type":"All","ConsistentScaleReversal":true}`. Use `"None"` in place
of `"All"` for confirmed fixed order. Both preserve the switch and
neither introduces reversal slots. A real reversal needs its pool and
positions. Keep unconfirmed entries out of the supplied file.

For example, to pin the last option and shuffle the other two, use this
JSON only if those positions are confirmed for QID8.

```json
{
  "QID8": {
    "choice_ids": ["3", "5", "9"],
    "randomization": {
      "Type": "Advanced",
      "Advanced": {
        "FixedOrder": ["{~Randomized~}", "{~Randomized~}", "9"],
        "RandomizeAll": ["3", "5"]
      }
    }
  }
}
```

Keep the exact choice IDs. Use `{"Type": "All"}` for a full shuffle or
`{"Type": "None"}` for a fixed bank. Each advanced policy must account
for every ID once, including hidden options. Preserve enabled balancing
and consistent reversal settings. The importer rejects duplicate question
IDs, stale lists and attempts to replace existing policies. It runs the
normal native compiler on the supplied settings. Check diagnostics and
the saved order before deployment. The original parsed QSF stays in
`report.source`. The layout file records author input and does not prove
what an earlier respondent saw.

## Screening references

Use the complete block inventory to distinguish an impossible screening
term from a failed conversion. A trash-only single-answer item with no
default cannot supply a visit for `NotSelected` (`deleted_radio`). A
`Contains` test piping a missing text-entry ID has no nonempty needle
(`missing_entry`). For `missing_numeric_entry`, both numeric row locators
and both question IDs agree, but the source has no definition or placement.
An absent answer cannot equal a positive integer literal. Zero, field
comparisons and negative tests still need review.
Check `inactive_branch_sources` and rehearse the other
terms of the branch. Unresolved definitions and external blocks can
invalidate these conclusions.

A `renumbered_radio` assignment records a reviewable inference. A required
menu now has IDs N+1 through 2N with matching recodes. The old ID from
1 through N names the position whose unique label matches the editor
description. Verify the prompt, both locators and the respondent paths.
Never use a label alone to rewrite an exclusion.

For a balanced control, `implicit_empty_blocks` on an alternative lists the
local Standard blocks that omitted `BlockElements`. This inference requires a
closed flow and a matching inventory of question definitions and placements,
including archived blocks. Null lists, referenced blocks, custom settings
and missing questions require review. The control still reserves a place
and can set fields for later routing. A passive completion counter may use
a final unconditional overwrite when every earlier exit, including automatic
quota stops, excludes counting.

For entry quotas, inspect `display_only_selections` alongside the saved
`condition`. The obsolete selection is false. The gate, other tests and
counting rules remain in force. Check the fresh limit before launch.

## Admission to a conditional draw

A branch may test whether a question was displayed or an option selected.
When every possible block is known, an unplaced question cannot satisfy
a positive test. The importer records the source and branch in
`inactive_branch_sources` and warns about `InactiveAdmission`. A matrix row
requires matching row IDs in the display test and answer recode locator.
The ordinary EDSL eligibility pool and skip rules handle mixed and empty
draws. Unknown library blocks, conflicting IDs and unsupported negative
tests still require review.

## Multiple-answer Profile matrices

Each nested answer belongs to a row and column. Static text and supplied
raster images become `QuestionCheckboxMatrix.cell_content`. Source IDs
become `row_<id>` and `column_<id>` even when labels are blank or repeated.
The importer checks every cell before attaching the scenario files. Full
row and column shuffles use independent EDSL ordering settings.

A practice grid may require a specific answer. The importer accepts a
single conjunction of Selected or NotSelected tests on this question,
one per cell, with at least one positive selection. It builds
`QuestionCheckboxMatrix.exact_selections` using source keys. Inspect
`data.profile_checkboxes` for the keys and any `profile_message` library
reference. Coopr uses standard retry text. Partial keys, disjunctions,
ragged banks, missing pictures and partial draws still need review.

## Timers before a conditional follow-up

On a fixed page with two passive timers around a prompt, an explicit
`inPage: false` on the dependent final question can require a submit.
Both timers precede that boundary. Check their distinct source IDs and
the shared page group in `page_timers`. If the entire group is skipped,
neither timer should record a visit. This rule does not assign a timer
to an arbitrary member of a random subset.

For a basic `RandomWithOnlyX` block drawing one question, a passive
timer participates in the draw just like the visible questions. On
the timer outcome there is no page to time. Removing that outcome
would increase each visible item's probability. Look in
`data.inactive_timer_draws` for the original metric keys and the empty
alternative. Test all intervals of the stored `QuestionRandom` answer
after reopening the survey. This import requires an unbalanced draw
with no display conditions, one passive clock and no other hidden
metadata. A fixed clock outside the pool has different semantics.

## Counterbalanced quizzes with scores

A balanced pick-one draw can offer several orders of the same fixed
blocks. Put a direct category score write immediately after the draw.
The importer records `rotation_scores` in the CLI output and report.
Use `allocation_question` to select the map of original IDs to answer
names in `rotation_inputs`. Only answers from that order can contribute
to `score_question`. Picture choices use their stable choice IDs.

When a training arm contains its own draw, the outer assignment gates
both that draw and its score. A control respondent receives neither.
Verify every order, a blank answer and a replay with stale answers for
another order. Direct score displays and multiplication by a positive
integer can use the saved total until another graded question changes
the category. Two adjacent copies of a score token in a string field
produce concatenated text, so 3 points yield `33` in that field. The
category score stays numeric. Confirm such repetitions before launch.

### Scores across independent sections

For two separately counterbalanced sections and a common final question,
give each section its own balanced pick-one draw. Keep the final question
outside both draws. At the end, use one `QuestionCompute` that reads the
selected order of each section and adds the fixed answer once. A saved
answer from an unselected order contributes zero, even after an edit.

Check `data.rotation_scores` after import. When `score_parts` is present,
use each part's own `allocation_question` and `rotation_inputs`. Then
include `fixed_inputs` once. The result goes in `score_question`.
An immediate feedback message may have an empty `fields` map when the
survey only displays the result. A fixed block can also show running
category totals from earlier submitted blocks. On a repeated quiz,
feedback at the start of a retry branch uses the preceding attempt.
A conditional score cannot supply a total outside its branch.

Check the category IDs in the original prompts against the scoring key.
Two differently labeled results can reference the same category. The
importer preserves that reference. Test zero, partial and full credit
for each allocation, including disjoint forms with a full block shuffle.
Partial item samples and ambiguous grade keys need review.

For a standalone `WeightedMean` prompt with single-choice inputs, the
[Qualtrics scoring rule](https://www.qualtrics.com/support/survey-platform/survey-module/editing-questions/piped-text/piped-text-overview/#PipingFromAScoringCategory)
uses the number of selected, scored options. Zero counts. Skipped and
unscored answers do not. EDSL leaves the result blank when the denominator
is zero and uses the unrounded mean otherwise. Verify the empty state and
display precision before publishing.

For ordinary display logic, submitting the controller and answering its
follow-up are separate visits. If further unconditional prompts precede
a final page timer, the timer belongs to those prompts. Confirm the
same timer binding when the follow-up is skipped.

## Shuffled quiz retries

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

## Navigation instructions with empty choice lists

Some exports contain repeated multiple-choice stems that instruct the
respondent to press Next. Both the choice bank and its order are explicitly
empty. A deleted option can leave a recode and a required-response flag.
The importer keeps a display step when the visible instruction repeats
on the live path or in another live branch, there is an optional copy,
and no answer reference, custom validation or dynamic list is present.
It matches visible text after collapsing whitespace and preserves each
copy's own formatting. It creates no answer from an old recode.

Check `data.navigation_messages` for the source question, optional
copy, original required flag and unused recodes. Confirm the intended
action before fielding. An empty bank by itself does not establish that
the author intended a display step.

## Pictures in rating rows

Single-answer Likert rows with library pictures become `QuestionMatrix`
rows. Each source choice ID maps to a stable key such as `row_7`.
`item_content` pairs that key with its picture and any visible text.
Keep the returned scenarios with the survey. The library filename can
disclose the intended answer, so the importer omits it from the label.
Inspect `data.matrix_row_content` and `data.archived_matrix_row_content`
after import. Check the displayed order and source keys after resuming
a shuffled grid. Missing images, unresolved versions and combinations
with write-ins, defaults or conditional rows require review.

## Rating image regions

For Like/Dislike regions, each row of a `QuestionMatrix` represents one
polygon. Use `question_options=["Dislike", "Neutral", "Like"]` and
`neutral_option="Neutral"`. Set `min_non_neutral` and `max_non_neutral`
to count marked regions across both polarities. A saved answer includes
every region, including those left neutral. For example, with a maximum
of one, `{"West": "Like", "East": "Neutral"}` passes and marking East
as Dislike would exceed the limit.

For QSF imports, inspect `data.region_ratings` and
`data.archived_region_ratings`. Each entry maps source region and
answer IDs to the row and option names. Keep the supplied graphic and
the matching `hot_spot` settings. Preview a click, a second click on
the same region and a third to clear it. Then resume the survey and
check the saved answer. A custom count of Neutral answers needs
separate review, as do nonstandard defaults and missing polygons.

## On/Off image regions

Supply the original raster and keep the Humanize settings and scenario
together. A region with answer ID 2 starts checked and ID 1 starts clear.
The importer uses choice IDs to look up the label for each polygon and
writes `preselected_options` in source choice order. Verify an untouched
submission and a cleared answer. The response is a checkbox list.
Cross-question count conditions still require review.

For an unreferenced On/Off item with no defaults or validation, the
export can list additional labels after the last polygon. The importer
keeps the clickable choices when their IDs match the beginning of the
choice order, with at least two matching regions. Inspect
`data.hot_spot_labels` for the region IDs and every trailing label.
Compare the image with the polygons before launch. A gap inside the
order, a default, a score or a downstream reference needs review.

A multiple-choice stem and its answer choices can both contain pictures.
Supply all of them in `graphics`. Check the stem in `prompt_content`
and the choices in `option_content` after reloading the survey.

## Start dates and incoming panel values

Use `--time-zone` to match the source account. [Qualtrics date piping](https://www.qualtrics.com/support/survey-platform/survey-module/editing-questions/piped-text/piped-text-overview/)
uses the account's time zone. The importer defaults to UTC because the
zone can be absent in the export. An English `${date://CurrentDate/DM}`
assignment at entry maps to the Humanize start date. For a model interview,
supply a formatted value in the column named by `report.start_date["field"]`.
A missing value stops the interview. Later writes, other locales and
unsupported formats stay under review.

A declared panel value may control a branch before a later, unconditional
literal overwrites it. Match each assignment to its own answer name. For
a substring test, include a longer code that contains the target.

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

A screen-out branch may set a field such as `status` immediately before
ending the interview. A later pick-one draw can reuse that name if every
group writes a literal value before its pages. The earlier write keeps a
separate answer and never participates in the draw. In the allocation,
`prior_exit_writes` maps the field to its earlier flow IDs. Match those to
`data.exit_writes` in the CLI report. Test refusal and each treatment
separately. A refusal must leave the allocation counts unchanged.

With unresolved branch-only quotas, an explicit `CountQuotas=No` exit can
still stop a respondent. Check the `EndSurvey` finding before deployment.
The stop alone does not establish that the remaining quotas count correctly.

Separate branches may each balance a sequence of choices, such as topic,
version and stimulus. Each level draws one alternative. A selected group
can show its pages and then set a different combination of literal fields
from its siblings. The importer checks field names across every group and
rejects references inside the draw to fields it would set after the pages.
An omitted field keeps its previous value, or blank if no earlier write ran.
Test an unselected branch and a selected group with an omitted field separately.

When a declaration combines a literal default with unrelated recipient
columns, the literal still takes effect at that location. A balanced group
can replace it later. A group that is skipped keeps the earlier value.
Read `data.allocations[].fields` for the resulting field questions and
`data.recipient_inputs` for scenario keys. A Recipient entry named
`group = 1` with no Value reads the whole key `scenario["group = 1"]`.
It does not set `group` to `1`. To assign a value, use a Custom field
with separate Field and Value entries. Check that labels differing only
in case have been resolved before import.

Rehearse the inner and outer orders independently. To build moving pages
with a fixed ending, run `ep skills show edsl-surveys --reference references/fixed-section-endings.md`.
When a quiz allows retries, try skipping a retry after entering a value in
it. Confirm the old answer cannot trigger the next display condition.

The original QSF is left intact. The importer keeps ambiguous replacements,
competing page layouts and unresolved subset sizes under review. An inactive
presentation switch cannot balance a subset when the selected mode presents
all choices. See [Qualtrics choice randomization](https://www.qualtrics.com/support/survey-platform/survey-module/question-options/choice-randomization/).

A uniform side-by-side response request becomes one optional Humanize table
with `request_response`. Differing column reminder policies require review.

## CLI import

```bash
ep surveys import-qsf study.qsf --output draft.ep --report import-report.json
```

A local file or HTTP(S) QSF URL is accepted. The command saves a draft and a
JSON report with normalized source IDs/recodes, question mappings, assignments,
skips, and diagnostics. Without `--report`, it uses `OUTPUT.qsf-report.json`.
Existing files are not replaced. With `--strict`, any review finding returns
exit code 5 and saves only the report. Review the report before running a draft.

### Reverse whole checkbox groups

When an advanced reversal lists group IDs, inspect
`data.choice_group_reversals` in the CLI or saved report. The reversal
pool defines forward group order. Each group supplies its own member
IDs. The importer retains the heading as `option_groups`, captions as
`option_labels` and stable answer keys in `question_options`. Consistent
reversals share the same direction with other participating questions.
Check both directions after saving and reopening. Incomplete groups,
mixed fixed slots and group-specific selection limits require review.

### Show amounts from a submitted allocation

A later confirmation can read a fixed-total row through
`ChoiceNumericEntryValue`. The importer resolves the original ID to a
keyed amount or a position in a fixed answer vector. A product can
combine submitted amounts and decimal constants, with exact division by
powers of ten. For example, 25 percent of a 63 percent share of $200 is
$31.50. Verify the summary table with a blank cell and with an explicit
zero. Same-page reads, shuffled rows and ambiguous arithmetic remain
unresolved.

### Repeat a task for the displayed choice

A timed page can display one option and advance before anyone clicks it.
For a balanced single-slot draw with an explicit pool, the importer saves
the original choice ID at page entry. A later `DisplayedChoices` loop uses
that same ID. Field 1 contains the displayed label and the remaining
columns come from the matching static row. A label can include an earlier
text assignment if all possible labels remain distinct.

Supply an allocation scope. Inspect `data.displayed_choice_loops` in the
CLI result or saved report. For each flow visit, `target` is the source
question, `draw` is its allocator, `rows` lists the source choice IDs and
`label_fields` identifies upstream text inputs. Test a blank answer and
a resumed page. Multiple displayed slots, ambiguous source visits and an
additional random row sample still require review.

### Ask for text or numbers only on selected rows

A respondent might check which products they tried and then enter prices.
A submitted matrix cell can control a row in a later text or numeric entry
grid or side-by-side table. A fixed block can collect the selection on one
page and ask for details after a page break. In-page changes require review.
The source and target may also belong to separate full block
shuffles. A source still waiting in the same shuffle is ineligible.

Inspect `data.cell_followups` from `ep surveys import-qsf`. In each record,
`sources` maps the source QIDs to native question names. For target row
`4`, a binding `cells["4"] == ["QID1", "9", "8"]` means that source row 9
must have answer 8 selected. The destination key is `row_4` regardless of
where either row appears. Entry grids use a `side_by_side` question.
Check `entry_kind` for `text` or `number`. The importer follows the validation
settings even when a field label suggests another type. For example, a
required plain text grid with Minutes and Contact needs both strings on
each visible row. Minutes can retain leading zeroes.
Read a value for field 3 at `answer["row_4"]["entry"]["3"]`. Unconditional
rows remain visible when all boxes are empty. If every row is conditional,
the importer installs a skip rule for an empty table.

With `--include-archived-questions`, records marked `archived` describe
definitions outside the live flow. To restore one, place the named source
grids first, append the table and install its `skip_if_empty` expression
with `survey.add_skip_rule(target, expression)` when present. Check the
response reminder and replay a blank, partial and full selection. The
rule requires the original native names. Rebind it if you rename a source.

### Reuse a follow-up after a balanced assignment

A Qualtrics block can ask the same follow-up in several arms. Its display
condition may list all the earlier choices joined by OR. The importer can
use the submitted choice in the current arm when one balanced field selects
exactly one arm, each arm has one distinct source and the alternatives
cover the full field domain. A nested branch testing whether a message
appeared then uses that visit's display rule. A negative selection, a
conflicting locator or an extra field write requires separate review.

Run `ep surveys import-qsf study.qsf --allocation-scope study --output study.ep`.
In `data.branch_followups`, match `value` to `sources[value]` and compare
`source_question` with the respondent's submitted answer for `choice_id`.
Exercise both outcomes in every arm and resume on the follow-up.

A reused closing page can collect a single logical browser observation.
Each declaration has the same key and fields, a distinct page and
`shared_across_pages: true`. The receipt's `end_flow_id` identifies the
immediately following stop. The importer requires this on every visit.
Use this setting only for alternative pages, since the latest submission
writes the shared value. Routing on a shared user agent is unsupported.

### Random integer requests inside groups

For an ordered group containing a Qualtrics `randomNumGen.php` request
followed by its block, the importer uses a local `QuestionRandom` and
`QuestionCompute`. These two questions travel with the block during a
full shuffle. A standalone group retains its original position. No request
is sent to the URL. Integer bounds are inclusive, and `StringifyValues`
determines whether the stored value is a string or a number.

Inspect `data.grouped_integers` and the report's `block_order` assignments.
For each `group_flow_id`, the names in `draw` and `question` should begin
the corresponding block under `shuffled_in`. A null `shuffled_in` denotes
a stationary group. Test both endpoints and reload the same attempt.
The importer leaves partial draws, repeated targets, jumps and groups
that read a sibling's field for review. Other services need separate
handling.

### First eligible displays and shuffled page timers

A section shuffle can repeat the same optional resource under several
topics. When each copy requires the other copies' choices to be
`NotDisplayed`, the importer compares eligible sections using their
one-based positions in the saved block order. A skipped section cannot
suppress a later copy. A displayed but unanswered prompt can. A one-way
check against an unconditional prompt hides only the dependent copy if
the source appeared earlier.

Inspect `data.first_eligible_displays` and the `first_eligible_display`
assignments for source IDs, order names and computed positions. This
requires a full shuffle with known entry conditions, static choices,
unique placements and no jumps. Partial draws, incomplete reciprocal
sets, disjunctions and unbound orders stay under review.

When several timers share a fixed page, a conditional timer can follow a
foreground question with the same display condition. The importer sets
`when_served` to its EDSL name. Inspect `data.conditional_page_timers`
in the CLI report. Exercise both paths and check the exported measurements.
A hidden timer contributes no visit. Compatible timers on a served page
measure the same interval, even if only one shows a clock.

For a passive Timing item within a full multi-page permutation, a skipped
message occupies its slot. `timer.slot_question` names that marker and
`timer.page.group` identifies its original group. Coopr derives the
respondent's page from the saved order. A page with no visible prompts
produces no visit. Deadline, visible clock, conditional and competing
timers in that pool need review. To create these designs directly, run
`ep skills show edsl-surveys --reference references/first-eligible-section.md`
or `ep skills show edsl-surveys --reference references/shuffled-timer-slots.md`.

### Check what each randomized page reads

For an unguarded pick-one draw of ordered groups, conditional literal
writes can follow the stimulus and precede other pages or nested draws.
The compiler checks every writer and preserves branch order. The branch
marker runs only for the selected group when its condition holds. Its
value computation carries the prior value through skipped branches.
Inspect `data.arm_writes` for the group ID, branch ID, marker and field
names. Check the value immediately before each dependent page.

For one essay field, the editor can retain old form rows. The importer
reports `inactive_essay_order` when a live prompt reads the single answer,
the field is placed once and no active reference addresses a specific row.
Plain text entry references can also span inert formatting tags.

### Record a reason before a shuffled exit

An ordered group in a full shuffle can contain a branch with one literal
field row followed immediately by a supported end action. Both steps use
the same skip rule. Each field has its own compute answer and travels with
its page. The value is specific to that exit. Later pages cannot read it.
The CLI lists the mappings in `data.exit_writes`.

A local radio question can control that branch after a full question
permutation. A sample, display condition or jump that can omit the
controller needs separate review. An entry quota can use equality tests
on the assigned fields or exclude the exit from counting explicitly.

### Keep screening exits separate from deployment URLs

An explicitly empty private quota group has no counters. A quota definition
or a quota read still requires a plan. A screen-out name left behind with
the switch explicitly cleared has no effect on a redirect. Response flags
and discard settings are checked independently.

An explicit redirect with an unsupported destination still ends the survey
when the respondent reaches that step. For example, a URL containing a
Qualtrics field reference needs deployment-specific configuration. The
importer reports the destination for review, omits it from Humanize and
suppresses any default redirect on that path. Only supported static HTTPS
destinations are installed. An unresolved condition, missing destination
or action affecting response storage or quotas still requires review.

### Supply completion messages from a Qualtrics library

When a QSF stores only a library reference, put the original plain text in a
UTF-8 JSON file. Use the exact `EOSMessageLibrary` and `EOSMessage` IDs from
the QSF. For example, `messages.json` could contain:

```json
{"GR_example": {"MS_finished": "Thank you for taking part."}}
```

```sh
ep surveys import-qsf study.qsf --completion-messages messages.json --output study.ep
```

In Python, pass the same dictionary to `edsl.interop.qsf.import_qsf` as
`completion_messages`. Supply the returned `humanize_schema` alongside the
survey when fielding it in Coopr. After submission, a respondent sees the
message for the ending they reached, including an inherited survey-wide
message where applicable. Missing library entries remain review findings.
This input accepts literal text and preserves line breaks. Rich HTML and
piped message templates require separate handling.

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

### Recorded screening outcomes

For a message repeated across randomized arms, a later branch or display rule with
`Displayed` checks whether any visit recorded `continued`. `NotDisplayed`
requires that none did. This mapping requires a native message for every
placement and the decision must follow them all. A question in the same
shuffle can come first and cannot safely use this test. It does not infer exposure
from a blank answer to a response question.

A positive `Selected` test can also point to a choice removed from a
remaining question. If the static menu has the same IDs in `Choices` and
`ChoiceOrder`, an ID missing from both cannot be selected. EDSL replaces
just that term with false. Check `report.inactive_choices` for the flow ID,
source question, choice ID and, for ordinary display conditions, target
`display_qid`. Dynamic menus, conflicting locators and negative tests
cannot use this shortcut.

When all immediate branches of a uniform pick-one randomizer have the
same entry test, the importer skips the whole draw if the test fails.
An eligible visitor gets one uniform draw, even inside a moving section.
A displayed fixed choice can establish eligibility when a different
choice on that question accepts a write-in. Check the actual choice ID.

When each ordinary follow-up submits separately and has its own trailing
clock, check the timer's native group. Several groups can have the same
exported page number. A follow-up skipped on entry has no timer visit.
Live in-page reactions still share their controller's visit.

When a single-choice question and its follow-ups each end with a clock,
distinct submitted selection rules establish two visits even if some
answers have no follow-up. With just one clock, inferring the same split
requires a matching prompt for every live option. A prompt for an absent
choice ID stays in the second group with a false guard. A blank or
unmatched selection skips that group and its clock. Inspect
``archived_timer_inactive_choices`` in the CLI output for unused blocks.

For a live option on a conditional question in a prior block, an explicit
visibility rule can establish whether a blank came from a visible question.
The importer rechecks the visibility rule before evaluating `NotSelected`.
Skipping the source leaves that follow-up hidden.

Check `report.inactive_branch_sources` before launch. A positive `Selected`
or `Displayed` test cannot match a question with no placement anywhere in
a self-contained survey flow. This can happen after removing a screener.
EDSL substitutes false for that test only. It keeps the other terms and
the guarded exit or block. The report gives the flow ID, question ID,
operator and whether the export still includes a definition. Check that
the missing placement was intentional. Negative tests, conflicting IDs,
loop references and incomplete block inventories still require review.

For a fresh response, a positive choice selection or question display
test can also run before its first possible source page. The CLI marks
these terms in `data.inactive_branch_sources` with
`reason="before_first_placement"`. For example, if a branch checks
“consent is No OR plan is Basic” before the plan question, only the
consent answer can trigger it. The plan question stays in its original
position. Check both consent answers and any early exit. A shuffled group
has no guaranteed internal order for this check. An earlier reference to
an external survey or missing block prevents the inference.

Inspect `data.empty_branches` for top-level branches with no actions.
A branch containing a stop still has an action even when its condition
is blank. A branch inside a draw may affect eligibility. Both require
their own routing checks.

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

For a blank Boolean expression with actions in a fixed path, inspect
`report.empty_branch_conditions`. The QSF doesn't say whether the
branch runs. Confirm the intended behavior with the author or a
reference run where all enclosing conditions pass. If the branch should
always run at that point, use the following pattern.

```python
from edsl.interop.qsf import import_qsf

draft = import_qsf("study.qsf")
entry = draft.empty_branch_conditions["FL_47"]
confirmed = {"FL_47": dict(entry, take_branch=True)}
report = import_qsf("study.qsf", empty_branch_conditions=confirmed)
```

Use `False` to skip the branch. Either value leaves parent conditions
and nested tests in force. Leave unconfirmed entries out of the mapping
so the import still flags them. If a condition depends on an answer
missing from the export, recover the rule from the author. A constant
would change that survey. The importer checks the survey ID, enclosing
path, ordered child IDs and `flow_sha256`, a digest of the original flow.
An edit to the parent condition, the ending or the order of earlier
steps invalidates the old decision. Regenerate older decision files that
lack the digest. Recheck changes to question wording separately. The
original document remains unchanged.
The mapping also works with `Survey.from_qsf` and the CLI option
`--empty-branch-conditions decisions.json`.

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

For a supported ending with a `Screened` or `QuotaMet` response flag,
`report.flow_endings` identifies the hidden compute question and its
`response_flag`. The question records that value only when the exit is
reached. Use the question name in the report to find it in results. This
preserves the exit label independently of the deployment redirect.
A quota label alone does not enforce a quota.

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
In an independent `PlaceInAll` group, EDSL can prove that individual
automatic quota matches are impossible and still execute the other
counters. A zero limit is already full, so this requires proof that
the automatic action can never match and no branch or question observes
its status. Recheck the source before restoring any block or importing
prior counts. Inspect `data.completion_quotas` for the remaining counters.

A single choice or numeric jump from the last question on a submitted
page to the end of the block can run after that page's quota checks.
Look for `after_check` in `data.deferred_jumps`. For example, a region
answer can skip the next page while a demographic answer submitted
alongside it still triggers a quota. A full counter ends the survey
before the jump. An open counter lets the jump proceed. The importer
checks that no skipped page could have an applicable quota. A later flow
branch on a multiple-choice answer also checks whether an earlier jump
bypassed the question. A skipped choice satisfies neither `Selected` nor
`NotSelected`, even if an earlier response is still present.

When an advanced exit enables the override without naming a termination
mode, EDSL withholds the survey-wide library text at that exit. Confirm
the intended message at each entry in `data.completion_messages_to_review`.
Other completions can still display the supplied default text.

An explicit screen-out may also specify a static message. Supply the
library text with `--completion-messages` and check the matching marker
in `survey.completion_messages.by_question` and `survey.discard_on_exit`.
The Coopr browser shows the notice once, without saving a response or
issuing a message token. Refreshing the page shows a generic notice.

For `IgnoreResponse=Yes` together with `CountQuotas=No`, a supported
`Screened` or `QuotaMet` stop with a default screen, static notice or redirect adds a
`discard_response` flag to the report and a marker to Humanize
`survey.discard_on_exit`. The CLI reports `QSF_DISCARD_ON_EXIT`.
Coopr removes the current attempt on that route and suppresses submission
callbacks. Model results still show the exit. Exit-only anonymization,
conflicting actions and a summary or saved completion message on the
discarded path need review. Test the retained route too.

A final field assignment can trigger a quota even when earlier branches
set a different literal before an excluded exit. Each earlier writer must
lead directly to a compiled no-count stop and must not match the condition.
A block-end jump may land immediately before the check at the block boundary.
A jump that could bypass a required check stays in review.

### Completion quotas

Use `import_qsf(source, allocation_scope="study-2026")` to enable simple
`ForBranching` quotas. Each counter starts at zero and uses the source
`Occurrences` threshold. An exported `Count` belongs to the earlier study.
Save and reuse the imported survey, backend and scope across respondents.
Provide a stable `agent.respondent_id` for local runs. Coopr supplies one
and keeps deployments and previews separate.

#### Simultaneous quota exits

A single page can fill more than one automatic quota. For example, a
respondent may qualify for both the age and region counters. A
`PlaceInAll` group allows both counters to match. It does not by itself
specify which ending to apply if one counts the response and one excludes it.
The draft lists unresolved pages in `data.quota_exit_conflicts`. The
`after` field identifies the page boundary and `count_on_exit` maps each
automatic quota ID there to its recording policy.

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

Confirm the order with the survey owner. If the region exit takes priority,
use `import_qsf(source, allocation_scope="wave1", quota_exit_priority=["QO_region", "QO_age"])`
or run the following with the actual IDs.

```sh
ep surveys import-qsf study.qsf --allocation-scope wave1 --output study.ep \
  --quota-exit-priority QO_region --quota-exit-priority QO_age
```

Supply every automatic ID on a conflicting page once. A missing ID leaves
the conflict open. Each page is still checked when submitted. The first
matching **full** counter in priority order determines the exit. A counted
exit records all matching counters reached so far. An excluded exit writes
none. Check `data.completion_quotas[].checks[].exit_priority` starting at
one. Test the two limits separately and together. Mutually exclusive choices
can share one ending when their redirect settings are identical, with
separate reads and limits for each choice.

An automatic quota can use a declared recipient column, even when no
other branch reads it. Supply the exact column name on each scenario.
Inspect `recipient_inputs` and `completion_quotas[].checks[].after` in the
import receipt. A segment match can be checked after the declared fields
are read. A conjunction with a later completion flag waits for that flag.
An age jump below 18 can bypass quota checks for ages 18 and up.
When another match is possible on the submitted page, EDSL can
defer a single numeric jump from its last question until after the checks.
An end-of-survey jump may share final quota writes with a library ending
when the survey default and terminal override use the same library
and message IDs and the override has no other effects.

A literal completion flag can share a declaration with an integer bucket
such as `$e{(${e://Field/code}%17)*3}`. The code must be an earlier,
unique recipient input. Supply one to fifteen ASCII digits. Missing or
malformed codes leave the bucket blank. The importer keeps leading zeros
on the original column, computes the remainder separately and never runs
the source formula as code.

A scaled difference such as `$e{(17*${e://Field/id})-${e://Field/offset}}`
uses the same digit checks on both recipient inputs. Supply both in the
scenario. The original strings remain available to later pages.

For an automatic stop with `CountQuotas=No`, a disjunction of choice tests
on fixed pages can share a counter. Each page checks for the first match
and a completion records once. An end-of-block jump after a different
qualifying answer on the same page waits for that check. Mixed conditions,
movement of a qualifying page and ambiguous exit policies require review.

Forward jumps on a static Likert cell use its row and answer IDs. Opposite
tests on one cell can target different destinations. A missing row matches
neither test. The importer tracks earlier jumps through their destinations
so a bypassed page cannot satisfy a later display requirement.

For example, a branch after an age question can end the survey when the
respondent selected 18–24 and that segment is full. Each `QuotaMet` or
`QuotaNotMet` check reads the current counter. A second check near the end
can screen out respondents if the segment filled while they were answering.
Inspect `excluded_endings` for explicit `CountQuotas=No` exits. For a
branching quota, `nonmatching_endings` identifies earlier exits where
no counter can match yet. For example, screening can end before the
first assignment to a qualifying group. An exit that may already match
needs a separate counting decision.
The final path tests the authored question or embedded-field predicate
before recording one completion per respondent per counter.

When a quota branch replaces an earlier assignment, preserve the first
reservation and use the final field value for routing and completion.
A fallback counter with `record_only` counts completions even if no
branch reads it. Test the early exit and both open and full paths.
Run `ep skills show edsl-shared-state --reference references/quota-fallback.md`.

For a balanced pick-one draw with quota conditions on its immediate
branches, inspect `quota_reads` and `eligible_question` in the assignment.
The importer reads each referenced counter once per reached draw. It
evaluates the branch tests against those observations before reserving
an eligible alternative. An empty pool skips the allocation and its pages.
If a selected arm writes a field, the automatic quota check runs after
the write, on the same side of the arm's pages as in the source. A second
draw may use the same field when the importer can prove the two draws
belong to mutually exclusive alternatives of a prior assignment.

Rehearse an empty pool, a single remaining alternative and a skipped
parent. Check both the reservation and the eventual completion record.
Run `ep skills show edsl-shared-state --reference references/quota-filtered-draws.md`
for a local exercise with three arrivals.

This follows [Qualtrics completion counting](https://www.qualtrics.com/support/survey-platform/survey-module/survey-tools/quotas/).
Concurrent respondents past the last check can both finish. For a hard cap
at entry, see the EDSL shared-state `survey_quota` example. An abandoned
reservation in that example still occupies a place.

Inspect `report.quotas` and the import diagnostics. Each independent counter needs a
record question. A derived admission check reuses those counters.

For a single `DontDisplaySurvey` quota, the survey checks the threshold
before the first question. In Humanize, `survey.entry_quota.question` names
that read. Coopr closes new sessions before creating a response and preserves
existing attempts. Restore the inactive message via `completion_messages`
using `InactiveMessageLibrary` and `InactiveMessage` from the action.
The action counts matching completions, including enabled early exits.

A balanced pick-one draw can hide full blocks with `DontDisplayBlock`.
Each block needs its own counter, a question always displayed in that
block and optionally a later, unconditional text field tested for
`NotEmpty`. The importer requires a single `PlaceInAll` group and a
`DontDisplaySurvey` action with threshold one on the conjunction of
all the block quota flags. It treats these flags as monotone and closes
admission as soon as every block is full. Check this interpretation
against your study's intended timing.

The first compute question returns open arm indices in draw order.
`survey.entry_quota.all_of` names the counters in that same order.
Coopr saves the pool at entry. The balanced allocator tracks assignments
among eligible blocks and each quota counts only qualifying finishes.
An admitted respondent can finish after the block fills, so a limit can
be exceeded. Test with two open sessions and a fresh link. Review
`block_id`, `alternative`, `displayed_qid` and `entry_qid` in the CLI
report. Other closure expressions and conditional exposures need review.

A question skip to `ENDOFSURVEY` can count when every counter depends
only on positive equality tests against immutable contact columns.
The entry check runs before those columns are read. Missing columns
default to blank. Check `contact_inputs` against your contact list.
The skip targets `question_exit_record` and bypasses the final Flow
redirect or message. A survey with no explicit final stop shares its
ordinary record step with the skip. Conditions that depend on later
answers or writes still require review.

An entry limit can share a `PlaceInAll` group with `ForBranching`
counters. When there are no explicit quota branches, the entry limit
alone determines admission. The other counters have `record_only=true`
and each records matching completions independently. A mandatory field
written only at the finish can rule out matches on earlier exits. Check
`nonmatching_endings` and `exit_records` for each counter.

For a `NotEmpty` quota on a repeated scalar text or number field, each
stationary branch visit gets a check after submission. A skipped visit
cannot match. Zero is a response. The first match fixes the quota result,
and an enabled quota exit records the response before stopping. Match
`checks[].exit_question` with `exit_records[].exit_question` when multiple
visits share one quota ID. Moving or ambiguous visits need review.

For `DontDisplayQuestion`, match `ActionElement` to `ActionInfo.HideQuestion`.
An independent counter in a `PlaceInAll` group can hide a fixed, unique message
or multiple-choice item. The importer preserves any existing display condition.
It reads the counter immediately before the page, evaluates a single supported
`Displayed` or `Selected` test after submission, and records a match at each
eligible exit. When the source question and target differ, keep both IDs.
A quota branch, an eligible-arm filter and a page can read the same machine
at different points in the interview. Check `checks[].before_qid` on the page
read and `checks[].after` on the match. An explicit zero limit starts full.

A group can also track a value from a single-field balanced assignment.
Only use a field that has a unique write location and a literal value for
each arm. A missing allocation scope, conflicting target IDs, multiple
limits on the same question, dependent group membership or a moving target
needs review before the group can record completions.

For `EndCurrentSurvey` without a quota branch, a supported question condition
triggers a check after its last required page. For example, if an East
shopper selects delivery, read the East delivery counter before showing the
next page. A full counter sends the shopper to a `QuotaMet` ending. By
default that exit records each match made so far, including overlapping
`PlaceInAll` quotas. `CountQuotas=No` on that exit suppresses these writes.
Inspect `checks[].after`, `exit_question`, `exit_records` and the normal
completion `question`. Restore library messages through `completion_messages`.
A submitted page can also trigger a supported `Displayed` condition.
Different settings require separate checkpoints or mutually exclusive
options on a single-choice question.

For an uncounted automatic stop, an OR of selections and numerical
entry comparisons can span fixed pages. Each page checks the same
counter only if it supplies the first match. A numeric comparison
requires a submitted answer, including when zero is allowed. Skipping
a later page cannot satisfy a required comparison on that page.
Inspect each entry in `checks` for its own `after` and `exit_question`.

A lone `NotEmpty` test on a scalar text field in a full block shuffle can
move with its page. Inspect `moving_check.order`, `block` and `steps`.
The normal completion write stays after the shuffle. Rehearse both orders
with `ep skills show edsl-shared-state --reference references/moving-quotas.md`.
Other checks inside randomized sections, other automatic actions, scheduled
resets and groups that choose among multiple matches require
review. For a simple `Q_TotalDuration < N` screen, Humanize supplies whole
seconds since the attempt opened, including time away. The survey saves
the value at that branch. A local simulation must supply the scenario
field named in `report.elapsed_seconds_field` or the survey stops there.

### Checking an inferred duration screen

Inspect `data.inferred_duration_screens` after `ep surveys import-qsf`. Each
entry names the original operand, proposed clock, comparison, seconds and
exit. The draft uses the inferred clock. The original QSF stays unchanged.
The CLI warns and `--strict` declines to save a survey with this finding.

The importer recognizes one adjacent letter swap within `Duration` only
when the opening flow declares `Q_TotalDuration`, the branch tests a
positive upper limit, writes `term=speeder` and screens out the respondent
without keeping the response or counting it toward quotas. A second
reference to the misspelling or a competing declaration prevents recovery.

Confirm the clock with the author before fielding. With a 60-second
inclusive limit, test 59, 60 and 61 seconds. Only the third attempt should
continue. Check that the first two leave no quota increments. A misspelled
operand may have behaved differently in the original live survey.

## Country conditions

When a branch reads a field assigned from `${loc://CountryName}` or
`${loc://CountryCode}`, check `country_branch_fields` in the import receipt.
It maps each supported field to its original location operand. For example,
a branch testing whether `residence` differs from “United States” uses the
country provider if an earlier top-level assignment copies the country name
to `residence` exactly once. Supply the two-letter code in `country_code_field`
for a simulation. Check any `EmbeddedData` findings for exports or other uses
of the raw location value separately.

A GeoIP `LocationMap` with a US selection supports `Is` and `IsNot`.
Each flat state or region (`RG|`) and metro (`MET|`) contributes to
the same union. The importer leaves unfamiliar or nested map shapes in
review. Coopr pins one Boolean per distinct map. For a simulation supply
that Boolean under `report.location_maps[i]["field"]`. Run
`ep skills show edsl-human-survey --reference references/location-maps.md`
for the construction and provider checks.

For `loc://CountryName` substring tests on a branch or a question,
inspect `report.country_name_checks`. Each literal fragment uses a separate
Boolean scenario field. `Contains` tests for true. `DoesNotContain` tests
for false. Compare the provider label verbatim, including case. A missing
label matches neither condition. Coopr requires a trusted name provider
to start a live attempt and stores only the Boolean result. A country
code alone cannot answer a substring question.

For an unused timed block, check `data.archived_country_name_checks`
and `data.archived_timer_inputs` in the CLI output. An archived notice
may also show choices from a prior page. If the active inputs are static,
single-answer questions in one uniquely placed source block, the timed
package can replay them before the notice. Use the archived timed package
to test both the labels and clock. The live survey remains unchanged.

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

GeoIP comparisons on a branch or a question support `EqualTo` and `NotEqualTo` on two-letter ISO country codes, explicit blank values and the exact country names `United States` and `France`. Other names and placeholder operands remain in review. The generated skip rules use `report.country_code_field`. Supply this field in a scenario for a synthetic run. For a browser attempt, publish the companion Humanize schema and configure the trusted country provider in Coopr. Unknown country data matches an explicit blank check and cannot satisfy a named-country inequality.

## Choice follow-ups

The importer follows [Qualtrics logic precedence](https://www.qualtrics.com/support/survey-platform/survey-module/using-logic/).
It evaluates each logic set separately and combines AND conditions before
OR conditions. For example, `A OR B AND C` means `A OR (B AND C)`.
Separate sets can express `(A OR B) AND C`. The same grouping applies to
survey branches, question visibility and live follow-ups on a Humanize page.
Unknown or conflicting connectors still require review.

A flow branch can use a literal Boolean or test both possible display
states of the same question. For example, `Displayed OR NotDisplayed`
makes a draw alternative eligible even when the question occurs inside
the draw itself. Joining the same tests with AND makes it ineligible.
The importer checks the whole question locator and requires a non-loop
reference. A test of one state alone still needs a known display history.

A flow branch after a block can use a unique submitted choice even when
a skip or sample could omit the source. `Selected` requires the actual
choice. A conditional `NotSelected` also needs a rule proving that the
respondent reached the question. A visible optional question left blank
can satisfy that test. A question outside the sample cannot.

A pick-one draw can lead to a block with a “start over” option. If
consecutive root branches repeat that block under the same positive
selection test, each test reads the immediately preceding attempt. A
skipped attempt ends the chain. A later display test for an option that
was always present on every visit uses the original draw. An intervening
block or a changed test needs separate evidence.

For an image-only radio question, supply the original choice graphics.
A later prompt using `${q://QID1/ChoiceGroup/SelectedChoices}` shows the
selected files in order, including duplicates. A blank answer contributes
no pictures. The pipe uses scenario files and the submitted choice key.
Check the prompt at the actual screen size because Markdown uses its own
image sizing.

When a conditional retry appears in several pick-one alternatives, an
immediate branch in each alternative reads its own retry. A branch after
the first fixed visit can also read that visit before a later copy appears.
The skip rule checks the original display condition again, so an answer
retained after an edit cannot make a hidden retry count as a miss. Negative
tests after multiple possible visits remain under review.

For a descriptive message, the saved `continued` acknowledgement can
establish exposure when the imported draw alone cannot. This fallback
requires a single non-loop placement. It leaves any unresolved display
or randomization settings in the report. It does not establish whether
a respondent saw an ordinary input or read the message carefully.

A later prompt in an ordered block can depend on a choice the respondent
did not select. If the source question was itself conditional, the follow-up
also checks its visibility. A live condition that changes on the same page
still requires a supported Humanize predicate. For single and multiple
choice questions with text boxes, the importer follows the selected label.
Both a bare optional label and a label with typed text select that choice.
Clearing the box while leaving the choice selected preserves the follow-up.
Testing the contents of that box is a separate predicate.

A display condition can also check whether a descriptive message appeared.
Within an ordered block, the condition uses the current visit. After a
repeated block, a message counts as displayed if any of its completed
visits showed it. This requires a known order and a translated visibility
rule at every visit. An earlier jump that could bypass the message prevents
this inference.

Some exports keep an in-page choice locator in `LeftOperand` but the action
only in the editor's `OpDesc` span. The importer recovers `Is Selected`
or `Is Not Selected` only if both source IDs, the original question wording
and a unique choice label agree. It never overrides an explicit operator.
Inspect `data.recovered_page_tests` and try both answers before launch.

A saved shuffle can still mention choices or matrix rows the author
deleted. When one uninterrupted random pool has fixed neighbors, the
importer checks the live definitions, `ChoiceOrder` and `NextChoiceId`.
It removes retired IDs, preserves surviving fixed boundaries and keeps
a strictly newer suffix fixed. Each suffix ID must exceed every ID in the
old layout. If one multiple-choice option survives in the random pool, it
has only one possible position. A split pool with deletions and additions
or a new choice inserted among survivors still needs review.

For a mixed deletion and addition, compare `data.appended_choices`
fields `retired_ids`, `remaining_pool_ids` and `fixed_ids` with the source.
A new ID never inherits the position of an old ID by matching its label.
This reconstruction describes the saved settings. Check any available
respondent display-order columns before relying on historical positions.

When a Likert grid has an old fixed layout numbered from one with no
random pool, the importer can preserve an edited `ChoiceOrder`. The
definitions and order must agree, every ID must be below `NextChoiceId`
and at least two original rows must survive in their original relative
order. Review the inserted IDs in `data.appended_choices`.

For a static form selected by a draw, a field's visibility follows the
selected form. Leaving the field blank does not change whether it appeared.
The importer checks the original field ID against the expanded inputs.

When building a timed follow-up from a brief, ask the required choice on
an earlier page. Apply the skip rule to the follow-up and bind the timer
only to its page. If a balanced assignment selects which choice to show,
use the same scenario field in both rules. Try changing the answer and
check that a hidden alternative cannot trigger the follow-up.

Run `ep surveys import-qsf study.qsf --include-archived-questions --output study.ep`
and inspect `data.archived_timer_inputs`. Each entry identifies the prior
questions and any original draw used by the separate archived survey.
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

When a single-choice or checkbox question has several text boxes, `write_in_options`
maps each fixed option label to `"optional"` or `"required"`. For example,
choosing “City” and typing “Lima” yields `"City: Lima"`. An optional text
box can also yield the bare label `"City"`. Randomization keeps each box
attached to its label. Dynamic labels, ambiguous prefixes and custom
text validation require review.

A checkbox answer lists each selected label once. For example,
`["City: Lima", "Region", "Employer: Lima"]` preserves two separate entries
even when their text is identical. Use `report.checkboxes[name].encode(answer)`
to recover the selected Qualtrics choice IDs and a mapping from IDs to text.
Selecting an exclusive option still clears all other choices.

For an advanced checkbox shuffle, a fixed choice may depend on an earlier
embedded field. Inspect `data.conditional_choice_slots` in the CLI output.
EDSL resolves those conditions before the ordinary deferred shuffle. The
other fixed choices keep their places in the visible list, including a
required write-in. An uninterrupted run of surplus random placeholders
can shrink when the pins and pool account for every choice exactly once.
A gap between runs, a missing ID, or a condition on a shuffled option still
requires review. Try both values of the field, refresh the page and check
that only selected labels reach a carry-forward question.

For fixed checkbox labels, a later prompt can use
`ChoiceGroup/SelectedChoices` for the labels or `SelectedChoicesTextEntry`
to substitute details. The importer uses a comma and space between values
and the order of the displayed choices. Review shuffled lists, image keys
and dynamic labels. Verify exact punctuation against a live export when it
matters to the study.

If an unresolved flow encloses an intact block, an explicit page break
still lets the next page use the current visit's answers. The enclosing
flow remains under review. This local binding cannot supply other blocks
or establish a routing condition.

For Constant Sum text boxes (`CS` with `TX` and validation type `None`),
the importer creates one numerical answer per source choice. `VR` stacks
the inputs, `HR` lays them out horizontally and `VRTL` shows a running
total. Only active per-input bounds constrain the answers. A stored
`ChoiceTotal` can remain when validation is disabled. Required sums,
advanced row draws and dynamic row labels still need review.

For independent boxes, a custom rule can require specific answers with
`NotEmpty`. Every test must reference a row of this question, joined
by AND. The CLI lists their source IDs under `required_choice_ids`
within each `data.numeric_rows` record. Zero is a submitted number.
For an OR of `GreaterThanOrEqual` tests covering all boxes with the same
threshold, check `at_least_one_min` in the CLI record and the Humanize
format of each row. Check `data.archived_numeric_rows` for inactive
questions. Coopr checks the submitted page. A bare model interview
answers the numerical questions separately. Mixed operators, different
thresholds and references to other questions still need review.

Inspect `data.numeric_rows` in the CLI response for the choice ID to
answer name mapping by question and flow. A full row shuffle uses fixed
page slots inside any surrounding block order. Run
`ep skills show edsl-surveys --reference references/numeric-rows.md`
to build and verify both levels independently of a QSF.

Qualtrics [Constant Sum bars and sliders](https://www.qualtrics.com/support/survey-platform/survey-module/editing-questions/question-types-guide/specialty-questions/constant-sum/)
can have no total requirement. With validation type `None`, supported
static bars and sliders become grouped numerical controls. Inspect
`data.independent_scales` for source row IDs and answer names by visit.
Look in `data.archived_independent_scales` for deleted definitions. Each
control has its own bounds. A saved thumb position controls initial
appearance only when custom starts are enabled. It supplies no answer.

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

For a single numerical text box with a picture, pass the original
`FileStore` under its Qualtrics graphic ID. Inspect `data.numerical_pictures`
and verify the Humanize `prompt_content` against the attachment in the
scenario. Keep the answer label and unit in the numeric row format. The
picture, formatting and label stay with that question when its block moves.

A slider's optional “Not Applicable” checkbox records `"NA"` in EDSL,
including for a required row. To match [Qualtrics slider exports](https://www.qualtrics.com/support/survey-platform/survey-module/editing-questions/question-types-guide/standard-content/slider/),
call `report.encode_slider_answers(result.answer)`. This returns submitted
slider cells keyed by EDSL question name, with a blank for the alternate
response. It leaves numerical zero intact. The original answers retain the
distinction between opting out and leaving an optional item blank.

For single-choice questions and checkboxes with named write-ins, `Empty` and `NotEmpty`
on `ChoiceTextEntryValue/<choice ID>` test the text entered for that option.
Selecting another choice or submitting just the write-in label leaves its
text empty. Repeated visits to a block use their own answers and forward skip
destinations. Ambiguous source IDs within a visit still require review.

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

## Reusing a randomly assigned choice

For a required single-answer question that displays one randomly sampled
option, `${q://QID1/ChoiceGroup/DisplayedChoices}` on a later page reuses
the submitted label. The draw happens once, even when several prompts
refer to it. Optional questions and draws that show multiple options
still require review because the answer alone cannot identify all the
choices the respondent saw.

### Submitted slider and numeric row conditions

A branch or later question can compare a submitted slider or independent
numeric box using `q://QID1/ChoiceNumericEntryValue/7`. The final ID is
the source choice, independent of the row order. A regular display rule
can insert a page break. Live in-page changes require a separate condition.
An unanswered row satisfies Empty and cannot pass an ordered comparison.
A zero is a value. A skipped controller cannot establish that the
respondent left a visible row empty. Review dynamic cutoffs, ambiguous
visits and sliders with a separate opt-out.

A group can collect a slider on a fixed page before shuffling its
follow-ups. The entire group can itself move. The importer checks that
the source precedes every possible order and uses native block orders
and numerical skip rules. A prompt such as
`$e{q://QID6/ChoiceNumericEntryValue/1 - 1}` uses the submitted row
value and a decimal offset. A missing answer renders an empty value.
No offset is applied to the initial thumb position.

For feedback that repeats a slider answer before a separate illustration,
supply the original raster with `--graphic`. Try a blank submission,
zero and a nonzero value. Reopen the message and check that the value,
picture and any footer appear in that order. Only text slots may read
a response. Picture attributes stay static.

A single matrix with a missing advanced row layout and a consistent
reversal flag still appears in `data.choice_layouts`. Inspect the block
plan's `question_reviews`. The outer shuffle can run independently when
no other placement shares the flag. Recover the row layout separately.

When each branch in a group checks an earlier rating for equality and
adds one to the same integer counter, the importer can emit one compute
question for the group. Every check retains its branch, row and answer
name in `data.numeric_row_counts`. A sum such as
`$e{ e://Field/first + e://Field/second }` uses each field's latest
value. The [construction example](../../skills/edsl-surveys/references/numeric-row-counts.md)
checks every order of three ratings and a threshold follow-up.

### Set an embedded field inside a single-option draw

A randomizer that always selects its only child has no allocation
decision to make. If that child sets embedded data inside a branch,
EDSL applies the write at its original position and keeps the branch
condition. Check the `conditional_literal_write` entry in the import
report. Its `branch_flow_id` identifies the gate and its `flow_id`
identifies the assignment. A skipped branch preserves the earlier field
value or leaves an unset field blank.

When building this design, use one conditional `QuestionCompute`
before the dependent questions. Compare its saved value in their skip
rules. Exercise both branch outcomes, including the path where the
write never runs. Keep a real randomizer when several outcomes can
occur.

### Reuse a display condition within a block

If a follow-up tests whether an earlier input or message appeared,
EDSL can reuse the earlier skip rule. This works for a blank visible
text box, a numeric input, a static option and a message with no answer.
A later selection test also checks that its controller was visible.
Changing an earlier answer can hide both questions even when a previous
selection is still in the saved response.

Check jump destinations first. In a fixed block, a jump past both
questions leaves their local relationship intact. A jump landing between
them or on the follow-up can bypass the controller. The importer requires
separate evidence of visibility across those boundaries. Subsets, live
in-page conditions and unresolved ordering need their own checks.

To construct this pattern from a brief, give both questions the same
eligibility rule. For example, if both depend on the respondent choosing
Yes on `gate`, use the following rules on an existing survey.

```python
for name in ("optional_note", "follow_up"):
    survey.add_skip_rule(name, "{{ gate.answer }} != 'Yes'")
```

If the brief only asks for a follow-up when the note is blank, use
`Empty` logic after the note submits. Repeated blocks compare the numeric
answer from the current visit when that entry is unique within the block
and its page has already been submitted. Test both orders with different
numbers so an accidental read from a previous visit is visible.

### Text entry follow-ups

Ordinary `NotEmpty` display conditions can read earlier text entries and
individual form fields. The importer binds a form field by its original
choice ID, even when the form displays the fields in another order. When
the source and follow-up share an authored page, the survey submits the
source before evaluating the follow-up. Live in-page conditions use a
different mechanism.

A single free-text entry can also skip to a later question or leave a block
or survey when the value is empty or nonempty. A blank or missing answer is
empty. Text such as `0` is filled. For later display conditions the importer
checks prior block exits and the source question's own eligibility, so an
old answer to a skipped question cannot reveal a follow-up. Ambiguous field
IDs and unresolved presentation order still require review.

For a one-field form, a jump must identify the actual field ID. For an
age screen using `LessThan` with a value of 18, 17.9 takes the exit.
18, blank and malformed text continue. A text entry can also jump when
displayed. The post-answer rule runs even on a blank submission. Hiding
the entry bypasses that rule.

A forward jump can name the clock at the start of a fixed two-item page.
Check `data.timed_jumps` in the CLI output. The original `target` is the
timer ID, `timer_companion` identifies the message and `destination` names
the EDSL question. The clock remains bound to its page group. A checkbox
count can supply its threshold in `Value`. Two single-row horizontal
sliders in the same ordered block can compare numeric answers when
the earlier row precedes all jumps and has no display condition. Missing
answers do not satisfy the comparison. A reference to a different row
or an unknown total normally stays under review.

A timed feedback message may explicitly subtract two score categories.
For two matching single-row sliders, EDSL checks that each score has
one contributor of weight 1 on this route. Other blocks in the same
pick-one draw cannot contribute. The message displays the current
answer minus the earlier answer, or blank when either answer is missing.

Check `data.timed_jumps[].slider_difference` for both score IDs and the
earlier row. If the first jump compares a required slider with a total
from a deleted multiple-choice question, the feedback expression can
identify the intended earlier slider. This requires exactly one eligible
prior slider, both answers required, matching labels and scales, a strict
greater-than test and a clock followed by the feedback message.
`inferred_from` preserves the original locator. The importer reports
`InferredSliderComparison`. Confirm the inference with the author before
launch. A missing definition, another reachable contributor or a different
slider reference still needs review.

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

## Repeated pages with a local counter

Some exports spell out every possible visit to a block. A group initializes
a counter, presents the block, then repeats it only if the respondent chose
a particular column zero times. Each continuation must increment that
counter by one and return to the same block. Identical tests can span
nested groups and consecutive branches. The importer checks the entire
chain before expanding it. It leaves changed tests, unknown row visibility,
automatic page splits and optional response grids for review.

Each visit has its own page group. Local literals and the visit number
determine which history rows appear in a SurveyMessage and which single
row is required in a QuestionMatrix. Its answer key uses the source row
ID, even when the displayed number differs. Choosing the stop column jumps
to a hidden QuestionCompute. It returns the first stopping count or the
last count when the respondent continues through the entire sequence.
When this chain owns every write and its order is known, later numeric
field reads can use that result. A following decision page can repeat the
same history bank, showing only the recap for that result beside its
controls. External writes and enclosing shuffles require separate checks.

To construct this design in EDSL, give each visit a distinct question name
and group the history and grid on one page. Build the post-answer rule with
`survey.add_rule(grid.question_name, condition, result.question_name)`,
where `condition` tests the chosen stop column using
`matrix_column_condition(grid, stop_label, ">", 0)` from
`edsl.surveys.rules`. Use a before-question skip rule on each recap when
the computed count differs from that recap's number. Test a skipped visit
after editing a previous response. A stale later answer must never win
over an earlier stop.

## Loop & Merge

A loop expands into one native block per source row. Each row keeps its
original ID and export tag even when two questions share the same tag.
Each placement of a repeated block has its own questions, draw and page
timers. In the import report, use `flow_id`, `block_id`, `loop_row` and `qid`
together to identify a response. For example, two visits to the same
row can both have the source export tag `M2_Wrong`. The field
`edsl_names` identifies their separate answer columns. A current-row
display condition reads the answer from its own visit.

### Numbered answers and random integers

A later display page can read the submitted text from a numbered row
of a fully visited static loop. For example, `${q://25_QID2/ChoiceTextEntryValue}`
reads QID2 in row 25 even if the table has only ten rows and this row
appeared first. The feedback pages may have their own permutation.
Use a permanent row key and one answer column per row when writing this
design directly. For a literal center and an entered width, the importer
uses `answer_scale` to compute the two endpoints. Empty or nonnumeric
operands give blank results. A final embedded write of the row's
`QuestionText` reuses the integer the participant saw. Each prompt
expression has a separate `QuestionRandom` and `QuestionCompute`.

For required text entries, Qualtrics can check whether **any iteration**
satisfies each numeric limit. The first response has to satisfy every
limit. Once accepted, it satisfies those checks for all later visits.

The importer records these limits in `loop_rows[].first_visit_ranges` by
source question ID and flags them for review. For example, `{"gt": "0",
"lte": "39"}` means the first response must be above zero and at most 39.
The draft accepts free text on every visit and preserves the original
spelling for feedback. Review the missing check before fielding.
`--strict` rejects the import. Optional, conditional, sampled and
mixed-scope self-tests still require review.

Inspect `loop_feedback` assignments for `recovered_operand`. A copied
upper bound can mistakenly use the row number as a question ID. Recovery
requires an absent question, a unique editor draft matching a sibling,
the correct row picture and the same interval template across the entire
set. Check the inferred ID before launch. A valid but different operand
is never replaced.

### Bounded retries

An ordered retry loop can stop on the first displayed success message.
The opening message checks that success has never appeared and exits the
block when hidden. Each attempt displays the opener, collects the required
numbers together and evaluates its own success condition on submission.
A native forward rule after success bypasses the remaining attempts.
Exhausting the table falls through to the next block without success.

Inspect `retry` on the `loop_rows` assignment. If a copied opener retains an
earlier table ID, the importer checks the earlier retry plan, table, unique
local question IDs, both locators and the editor caption. It records the
old ID in `referenced_block` and emits a `LoopReference` diagnostic. Confirm
the inferred target before launch. Shuffled attempts, ambiguous copies
and other exit conditions still need review.

A later page can pipe a text entry from its own visit. The source must
be an unconditional text input or form field on a preceding page.
When several branches share an entry block, a later block within the
same branch can read that branch’s submitted text or number. Check both
paths after reloading the package. A follow-up after the branches rejoin
still has an ambiguous source and needs review.
A prompt can also read plain text guaranteed by an earlier assignment.
For an earlier required binary choice, the selected and unselected labels
can appear in row options when the fixed text keeps the options distinct.
Check both input answers and reverse the row order. See
`ep skills show edsl-surveys --reference references/visit-pipes.md`.

For a picture that changes with the row, supply a local file for every
image. For example, a row with `IM_cup` in column 1 can use
`<img src="https://study.qualtrics.com/CP/Graphic.php?IM=${lm://Field/1}">`.
Pass `--graphic IM_cup cup.png` to the QSF CLI or provide
`graphics={"IM_cup": FileStore("cup.png")}` in Python. The importer
also accepts the ControlPanel path and complete URL cells. It reads only
the supplied files. Keep the attached scenarios with the survey. Check
the rendered image and timer key for each row after shuffling. An unused
timed loop keeps its own scenario list in the archived block.

For static tables, a stale `QuestionText_Unsafe` draft may mention a
column absent from every row. When the live prompt and description
identify the same field, the importer expands `QuestionText` and leaves
the draft in the original source. Missing live fields require review.

Numeric row keys use numeric order. Named rows such as `M2` and `M10`
keep their authored order before any draw. Repeated blocks with missing
or duplicate flow IDs and references to an unspecified visit require review.

For **Entered Choices Text Entry** (`EnteredChoicesTextEntry`), each
filled field on a submitted form creates a visit. If a participant lists
French, leaves the second field blank and enters French again, expect
two visits with separate answers. Match each `loop_row` to the original
form choice ID. The text entered in that slot supplies `Field/1` in
prompts and form labels. Without a shuffle, visits follow the form's
`ChoiceOrder`. A random subset filters the saved order to filled slots
before applying the limit. A subset with a conditional source that
could retain stale text still requires review.

A check such as `BL_drinks,2 EqualTo lm://CurrentLoop` applies to the
source row with ID `2`, wherever it appears in the draw. Inspect
`data.loop_rows[].recovered_loop_tests` after `ep surveys import-qsf`.
When two static loops are direct alternatives in a pick-one draw, a copied
question can still name its original block. EDSL infers the local row only
with a matching question, condition and row table in the named alternative.
It allows a consistent English article change across all first-column
labels and records `article_change` in that case. Verify the inference
against the study design before launch. Missing IDs, conflicting cells and
blocks that can both run still require review.

A one-page full shuffle within a loop gets its own question order per row.
In basic mode, the current questions define the pool. In advanced mode,
numeric position keys preserve the relative order of the saved slots even
when the keys have gaps. Reopen the survey and check the order within
each row as well as the order of the rows themselves.

A same-page choice test
uses the answer from its own row and visit. Check that changing Yes to
No hides the follow-up before advancing.

The importer can also reuse an earlier selection or a bound field in a
row display rule. A cell consisting of one embedded field can use its
single guaranteed literal value. Recipient values and fields with multiple
possible assignments still require review. Both `${lm://Field/1}` and
`${lm://Field/1/}` select the first column.

### Refer to one earlier iteration

A later block can use a display condition or a flow branch that names a
particular source row. For example, `BL_topics,6` with
`q://6_QID3/QuestionDisplayed` asks whether the participant saw the message
in row 6, regardless of where it appeared. A SurveyMessage records
`continued` when the participant advances. An optional input with a blank
answer cannot establish that it was shown.

The importer also supports a selected choice and supported text or numeric
entry comparisons on an earlier row. A positive test fails when the row was
skipped. For a sampled loop with a downstream reference, EDSL saves the
candidate permutation and records the first eligible row IDs in the answer
named by `selection_question`. Skip rules keep the remaining rows out of the
interview. Read that answer to recover the sample.

The block must finish before the decision and have a unique placement.
The block ID, row ID, question ID and left operand must agree. A positive
`Selected` test with scope `any` matches when at least one submitted row
selected the named choice. After a loop this works with shuffled and
sampled rows. Inside a fixed loop it checks through the current row.
A copied one-row block can retain a different loop block ID. For that case
only, the importer uses the earlier local question if its ID has exactly
one active placement.

After a complete static loop, `evaluateAllInArrayFunction` can test a
single slider against the same numeric value in every row. Fixed and
shuffled orders use the same answer IDs. A zero counts as an answer.
One missing or different value makes the test false. Sampled rows,
conditional visits, mismatched slider IDs and tests inside the loop
require review for this operator.

### Row order and sampling

In a static loop, `${lm://CurrentLoopNumber}` is the one-based position in
the respondent's drawn order. `${lm://TotalLoops}` is the number of rows
drawn. For example, row 17 can be shown as 2 of 5 in a five-row sample.
The EDSL runner and Coopr derive `run.block_positions` from the saved
block order, including on refresh. A fixed loop uses its written order.

Question-driven loops can use selected or unselected choices from a
previous single-choice or checkbox question. A Likert matrix can supply
the rows where a specific answer was selected, including multiple-answer
matrices. Field 1 is the source label. Native skip rules guard every page
of each row.

For a random subset of answer-driven rows, EDSL saves a uniform permutation
of all row blocks at the start of the interview. After the earlier answer,
a hidden `QuestionCompute` keeps eligible IDs in that order and takes up to
the requested count. For example, if five of ten rows qualify for a sample
of three, each of the five has the same chance of being shown. If only two
qualify, both appear. If none qualify, the interview continues past the loop.
The response named by `selection_question` in the loop assignment contains
the ordered source IDs. The saved block order contains the candidate order.

Numbering in these subsets uses the actual selection. Reopening the same
attempt with the same answers preserves both row order and numbering.
A fixed opening prompt can stay first while the other questions on that
page shuffle independently for each row. Numbering in unsampled
answer-driven loops still requires review.

### Carry selections into a choice or ranking

A single-choice follow-up can offer the one label submitted on an earlier
page of the same ordered block. For a radio button or dropdown named
`pick`, the options are `{{ [pick.answer] }}`. The brackets keep even a
numeric-looking label such as `001` intact. A blank answer skips the
follow-up. A blank prompt leaves the option visible with a visually hidden
“Previous selection” label in Humanize. Check `selected_choice_source`
in each question mapping when the block repeats. The source must have
fixed, distinct text labels and occur once per visit. Same-page radio sources and coded answers need review.

A single-choice follow-up can also read a radio or dropdown from a
different block when both placements are unique and their order is fixed.
It retains the earlier question's skip rule alongside any extra branch
condition on the follow-up. After changing a route, a retained answer
from a skipped question cannot make the follow-up visible.

For `ChoiceGroup/SelectedChoices`, put a fixed-label checkbox on an earlier
page in the same ordered block. A single-choice or checkbox follow-up
uses `question_options="{{ traits.answer }}"` with the source question's
actual name. An empty answer skips the follow-up. Shuffle again only
when the follow-up requests it. A loop binds both items to the same row.

For a radio follow-up in a fixed, non-looping block the importer can
insert the submission boundary after a checkbox even if the export
omits the break. A single final Other choice on either type of source
can carry its label. The existing `selected_choice` filter removes the
entered detail and preserves the order of the submitted labels. A choice
whose label starts with the Other label followed by a colon is ambiguous.
Check that any target recodes map every `x<ID>` to that exact source ID.
A follow-up also inherits its source's visibility condition.

An exact required `ChoiceRange` can supply a required drag ranking.
Rank only the submitted labels and start the ranking empty. Use
`report.rankings[name].encode(answer)` for the rank positions by
source ID (`x7` for source choice `7`). Check recode diagnostics for
entries left over from an earlier version of a list.

With `include_archived_questions=True`, inspect
`report.archived_questions.carry_forward_blocks[qid]` for each restored
follow-up. Each value is a separate import result. A deleted target can
use a copy of a live source or a unique source from the same trash block.
An unused standard block must place its unique source before the target.
A source gated by an earlier radio selection can include that controller
as a separate first page. Restored page breaks are a reconstruction. Check scenario inputs under `assignments` before
replaying shared display conditions. Keep the pair out of live flow.

A horizontal slider using `ChoiceGroup/AllChoices?displayLogic=0` copies
the complete source list in definition order. The target controls its
own row shuffle, range, labels and starting positions. Inspect
`carried_slider_rows` in its question mapping. Supply any listed
`scenario_fields` when restoring a slider with archived field references.
A missing locator or a filtered list needs review.

For a branch comparing an embedded string with a piped, single free-text
answer, `Contains` and `DoesNotContain` require a nonempty answer. Both
are false for empty or missing answers. This is the importer's convention
for optional inputs. It preserves leading zeros, punctuation and case.

An embedded search term can also come from a recipient scenario column
declared before the branch. Supply its exact field name, even if the field
appears only on the right side of the comparison. The same blank rule applies.

For routing fields such as `Earlier study 2`, the crosswalk preserves the
source label and gives each unconditional write a separate compute name.
Only plain, ordered writes qualify for this fallback. Ambiguous spellings,
duplicate keys within a declaration and unrecognized writers stay under review.
An `answer_text_write` can copy a prior free-text answer alongside a literal
in one declaration. A formula or an unavailable answer keeps the declaration
under review. Verify the `answer_inputs` crosswalk after saving the survey.

### Standalone library images

For a Qualtrics Graphic element (`DB/GRB`), supply the original PNG, JPEG,
GIF, WebP or BMP as a `FileStore`. Use the library ID as the key, or
`("IM_boxes", "2")` for a particular version. Repeated displays of the
same version share a scenario field. The original file bytes, MIME type
and caption travel with the survey and its scenario list. Preserve both
when exporting. Check that each timed display appears on its intended
page. This mapping covers standalone displays. Other question types and
individual model providers can have narrower format support.

A graphic with `TextPosition` set to `inline` keeps its caption before the
library image. If a block shuffle fails to import, inspect the diagnostics
for individual items inside the draw. A missing captioned image or an
unmapped slider can prevent an entire block order from being created.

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

A static graphic can retain a separate file ID in the export. For
`DB/GRB` with `WTXB`, both library IDs, `IncludeDescription=OFF` and
no download settings, the importer displays the supplied image with
the active question text. The [Qualtrics selector definitions](https://developer-docs.qualtrics.com/docs/public-api/surveyDefinitions/schemas/get-survey-version-response/)
identify this as a graphic with text. The [content type guide](https://www.qualtrics.com/support/survey-platform/survey-module/editing-questions/question-types-guide/static-content/descriptive-text-and-graphic/)
distinguishes an image from a downloadable file. Treating the second
ID as an editor reference is an inference. Verify that choice against
the intended survey before publishing.

Check `data.graphic_file_references` by QID. Supply the image under
`graphic_id` with the recorded version, if any. Confirm the caption
appears once, the original image survives reload, and the retained
`file_id` and any `editor_draft` remain in the report. Missing images
and explicit download settings require review. For an archived graphic
whose sole link has prose in place of a hostname, the archived message
shows the label as text. Inspect `inactive_caption_link` in the archived
question record before reuse. The original destination remains inert.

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

### Row images

Supply a raster `FileStore` for each image in `graphics`. An exact source
URL takes precedence over a Qualtrics library ID (`IM_…`). External raster
URLs require exact matches. The importer never fetches them.

Several images in one prompt retain their source order, including repeated
uses of one file. Supported multiple-choice layouts can use one distinct
image per option. Each option references its own scenario field, so the
value and image move together when choices shuffle. Missing files,
mixed text and image options, and unsupported attributes require review.
Coopr determines image dimensions and line wrapping.

Static loop rows can insert earlier single-choice answers and text entries
into prompts. For example, a cell can read
`${q://QID1/ChoiceGroup/SelectedChoices} should offer more courses`.
The prompt that uses `${lm://Field/1}` displays the selected label and the
rest of that sentence. Each response keeps its source row ID even when
EDSL shuffles or samples whole rows.

The referenced answer must be available before the loop. A multiple-choice
option can also use an earlier answer through a row field. For example,
`$2 for ${lm://Field/1}` and `$4 for ${lm://Field/1}` can name a recipient
entered in a previous form. The fixed amounts keep the labels distinct even
when the name is blank. Labels that can collide, labels used in routing,
HTML attributes and unrecognized expressions require review.
A translation stored for a disabled language is omitted from expanded rows
only when the QSF explicitly offers the base language alone. The original
QSF retains the translation.

## What the OSF corpus shows

Run the audit from the repository root with an EDSL development environment:

```sh
python -m scripts.audit_qsf_capabilities /path/to/osf/downloads
```

The audit deduplicates files by SHA-256, parses the survey definition, and examines each question referenced by a block in survey flow once per file. Branches count as potentially reachable. These counts measure authored configurations. They cannot establish which pages a respondent saw. The command also runs small hand-authored questions against the EDSL answer validators, independently of QSF import.

The initial snapshot contained 4,161 files, 3,599 distinct by content. Of those, 3,597 parsed. The two remaining files were empty or HTML. Parsing is only the first stage of an executable migration.

| Source configuration | Distinct files | Questions | Native behavior observed |
| --- | ---: | ---: | --- |
| Multiple-row, single-answer Likert matrix with force response explicitly off and validation type unset or `None` | 570 | 3,457 | The importer builds 3,414 of these items with `allow_partial=True`. Another 26 have validation settings requiring review and 17 lack static column options. Dropdown presentation and request-response reminders are flagged separately. |
| Checkbox with an exclusive choice | 36 | 135 | All 135 items map their authored exclusive choices to `exclusive_options`. Selecting an exclusive choice alone satisfies the minimum selection count. Mixing it with another answer fails native validation. |
| Rank item with per-choice text entry | 4 | 4 | Three items produce draft ranks with `choice_fields`. The fourth (QID576) asks for three of 13 in prose and has no machine-readable rank count. The importer reports that ambiguity and omits the item. |

- **Partial matrices.** In the Chou study, QID10 has 20 rows. Using the CSV machine header to identify those rows gave 633 complete matrices, 25 partial and 115 blank. Replaying the 658 nonblank records through the imported matrix reproduced every original cell across its 20 columns. The 115 blank records alone cannot establish whether respondents saw the matrix. To repeat the cell comparison, run `EDSL_QSF_CORPUS=/path/to/downloads pytest -q tests/surveys/test_qsf_import.py -k chou`. [Source survey](https://osf.io/3f49d/) · [Coded responses](https://osf.io/3h7a8/) · [EDSL #2814](https://github.com/expectedparrot/edsl/issues/2814)
- **Exclusive checkbox.** In QID125 of the longitudinal diet survey, source choice 7 is exclusive and reads “None of the above”. The local model validator rejects this choice together with another answer. `report.checkboxes[name].encode(answer)` recovers selected source IDs and write-in text, including QID125’s choice 8. [Source survey](https://osf.io/2j54x/) · [EDSL #2843](https://github.com/expectedparrot/edsl/issues/2843)
- **Rank with attached values.** QID6 in the travel pilot asks for ten rankings and an amount for each trip. The native answer carries an ordered `ranking` and a `choice_values` dictionary keyed by option label. The importer reads the ten numeric bounds (0 through 500). Use `report.rankings[name].decode_response(rank_cells, value_cells)` and `encode_response(answer)` with original choice IDs for both column sets. Humanize currently has no per-choice rank input. [Source survey](https://osf.io/ag57m/) · [EDSL #2844](https://github.com/expectedparrot/edsl/issues/2844)

## Randomization support at import time

Survey flow branches can compare a single earlier text entry to a literal.
A display rule can use the same comparison after a page break in an ordered
block. Same-page text reactions still require review.
A number-validated entry uses numeric comparisons, so a threshold of 18 includes
18 only for an inclusive operator. A free-text entry keeps leading zeros and
supports equality, substring and empty tests. Text matching is case-sensitive
unless the export sets `IgnoreCase` to 1. A flow branch can also compare a single-line
answer or a field in a static form against a numeric cutoff. It uses the same
decimal parsing as a forward skip. For example, `017` is below 18 and differs
from the text `17`. Blank or nonnumeric text fails an ordered comparison.
Form field IDs come from the locator, regardless of the displayed order.
A conditional entry on a fixed page must have been visible for a later
branch comparison to match. Ambiguous visits, dynamic form rows and piped
operands still need review.

An unconditional literal embedded-field write after a page becomes a background
compute question at that point. Later pages and branch conditions can read its
text value, including leading zeros. The assignment report identifies the
source flow ID and generated question for each field.

A single declaration can initialize a conditional flag and a second
flag that always changes after a page. The importer tracks both defaults
when all subsequent writes to the second flag are separate, unconditional
literals with the same field spelling.

For assignments inside branches in an ordered flow,
the importer records whether the branch was taken. A later matching branch
replaces the prior value. An unmatched branch preserves the prior value, or
leaves the field empty if it has never been set. The branch report links
each write to its source condition and the compute question carrying its value.
A branch can combine plain text with an earlier free-text answer and a
previously assigned field, as in `Dear ${q://QID1/ChoiceTextEntryValue},
you chose ${e://Field/plan%20name}`. The report records both inputs under
`conditional_piped_write`. A later prompt can display this field, including
literal braces in an answer. The importer keeps comparisons that require a
known list of possible values under review. References to future questions,
fields written in the same declaration and authored template code also need
review.

For a confirmation page, a positive choice can copy a required text
answer shown under the same condition. A correction can instead copy
`${q://QID2/ChoiceTextEntryValue/5}` from the selected radio option.
The built-in `write_in_text` filter extracts just its text. Inspect
`data.branch_answer_copies` for the source answer and destination of each
write. A later branch may use `Contains` or `DoesNotContain` on the
saved string. Test an unchanged answer, a replacement, and a path that
skips both questions. Check validation separately, including any email
format required on the correction.

An unresolved write, active question script or opaque flow action can leave
later field references under review.

A randomizer configured to present zero elements from an empty list has no
respondent action. In a sequence, the next element runs immediately, including
an entry-time treatment draw. An empty alternative inside a larger randomizer
retains its slot in that draw.

A randomizer that presents one of one child elements executes that child at
the authored position. A wrapped branch still tests its condition. A wrapped
embedded-data assignment at entry can supply attached scenario values. If the
child contains a draw with multiple alternatives, that inner draw keeps its own
allocation policy. Unknown wrapper settings require review.

A flow randomizer that selects exactly one child block with even presentation
disabled becomes a persisted `QuestionRandom` draw and equal-probability routing.
Simple alternatives that assign fixed embedded-data tuples can also be
translated; their source IDs and assignments are recorded in the report.

For an embedded field guaranteed to contain one of a fixed set of treatment
codes, the importer can evaluate `MatchesRegex` once per code. For example,
`^LR` over `LR01`, `LR02` and `HR01` becomes a membership test for `LR01`
and `LR02`. The saved survey uses the original strings. Patterns support
simple ASCII literals, dots, optional anchors and at most one single-character
quantifier. Patterns and codes are limited to 128 characters. Open-ended
inputs, unsupported syntax and matches that depend on case sensitivity
require review.

A pick-one randomizer can select an ordered group that asks a question
and then branches on its answer. For example, draw one product, ask whether
the respondent has used it, then show the follow-up only for a Yes answer.
Keep the branch inside the group. A direct branch under the randomizer
instead determines eligibility before selection. Both answers count toward
the assigned product when balancing. If groups reuse a question, check
that the follow-up reads its own visit and that an early exit in an
unselected group cannot end the interview.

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

A pick-one treatment can assign a literal row and then run another pick-one
draw. Each level keeps its own policy. Even draws use independent shared-state
allocators and uniform draws use saved random questions. Only a reached
draw assigns a treatment. If sibling draws set the same field, later prompts
receive the value from the selected path. The importer checks the complete
tree before allocating anything. Unsupported actions, different field sets
within a draw and writes to the same field outside the tree require review.

When a flow draws several complete blocks without replacement, uniform sampling
uses `randomize_block_order(..., sample_size=k)`. With even presentation, the
shared-state allocator selects the `k` least-assigned alternatives at draw
entry. Native block randomization determines the presentation order for each
interview. Pages inside a selected block stay together. An unreached draw
contributes no allocation counts, and retrying a respondent ID in the same
allocation scope reuses the selected members.

A flow randomizer that presents **all** child blocks maps to native
`randomize_block_order()`. With even presentation enabled, every draw includes
each child once. Its order still varies by respondent. Static groups and nested
full-shuffle randomizers are supported. Each block travels as a unit.
[Qualtrics randomizer settings](https://www.qualtrics.com/support/survey-platform/survey-module/survey-flow/standard-elements/randomizer/)

A full shuffle can sit inside a branch and contain its own groups, branches,
full shuffles, samples and one-of-N draws. The importer checks nested branch conditions
against the inputs available before the outer shuffle. A condition that depends
on an answer in a movable sibling still needs review. Balanced selections use
the shared-state allocator only when their draw is reached.

A sampled alternative may itself draw a subset of blocks. For example,
choose two of three sections, then draw two of three product pages inside
the first section if selected. Each draw keeps its own membership policy.
The inner pages stay together in the outer order. In the report, match
each `block_order` and any `balanced_block_subset` to the original
`flow_id`. Give repeated placements distinct flow IDs. The allocator's
private result travels with its compute question. An additional question
reading the same shared snapshot can make the order unsafe.

If only the parent uses `EvenPresentation`, verify its reservation and
the uniform sample size on the child separately. Compare the saved
rules with `ep skills show edsl-shared-state --reference references/mixed-nested-draws.md`.
An inner order can be planned even when its parent is skipped. Use
submitted answers to check which items were shown in a scripted run.

A full permutation may include an End Survey element. The importer moves
the hidden stop as its own block. Only the prefix before the stop is
served. A uniform or balanced pick-one draw can also select among explicit
endings. If a selected arm contains its own pick-one exit draw, the inner
reservation runs only for that arm. Match the single submitted stop in
`flow_endings` to the completion settings. Unknown exit effects still
require review. Unsupported redirect destinations need separate setup.

A branch can move ahead of a single-answer radio question if its condition
requires two different options to be selected simultaneously. The condition
is always false. The importer checks the source IDs, locators, single
placement and Boolean groups before making this simplification. A
checkbox question or a satisfiable alternative still needs its input
before the permutation.

Basic block settings can shuffle all questions (`RandomWithXPerPage`) or draw a
specified number without replacement (`RandomWithOnlyX`). The importer uses the
same question pool and page-size rules as the corresponding Advanced layout.
A page size of zero puts the draw on one page. Blocks that each select one of
several questions can draw independently on entry using native background random
questions. This also applies to an Advanced layout with a single subset slot
and no fixed prompts when the page size is zero or omitted. A survey-wide
page limit counts the one displayed question, even when the bank spans many
candidates. Unsupported combinations retain a question-randomization diagnostic.

[Excluded Items](https://www.qualtrics.com/support/survey-platform/survey-module/block-options/question-randomization/)
in Advanced layouts are recorded in `excluded_question_placements`. Their
`Undisplayed` IDs must be unique, belong to that block and be absent from
all fixed and random positions. A valid layout omits them before pagination.
Only a closed flow with every placement excluded can resolve a whole-question
`NotDisplayed` test this way, including across shuffled siblings.
Use `include_archived_questions=True` to retain unused definitions separately.
Excluded page timers and browser metadata still require placement review.

An Advanced block that fixes every item in the original order with empty pools and
no pagination keeps its original single page, including its timer.

When an Advanced layout fits on one page (unlimited or explicit capacity), the importer
can permute a contiguous run of prompts between fixed items. The saved native
order policy names the pool and the Humanize timer stays bound to the whole page.
A uniform subset on one timed page uses the same order policy plus
`sample_questions()`. The bank keeps every eligible question. Each respondent
sees the requested count without replacement between the authored fixed items.
When several blocks draw independent subsets, the importer uses
`randomize_block_order(..., sample_size=k)` with one question per alternative.
Each draw keeps its own count. Adjacent alternatives can move together inside
a display group as long as the entire draw stays in that group. Fixed prompts
and the page timer remain in place. The saved respondent plan records the
selected and omitted questions across all draws.

With `allocation_scope`, an evenly presented one-of-N subset uses a shared
allocator immediately before its page. Reaching the page counts once per
respondent and block. Resuming returns the same source QID. Its native questions
appear together in the subset slot, and the fixed items keep their positions.
A single balanced slot can also set the page size to one. Shuffled sections
can carry separate allocation counters when each allocation is read immediately
by its own compute question. The runner preserves dependencies on earlier
answers. A shared counter or another prompt that reads the snapshot still
requires the original read order.
[Question randomization](https://www.qualtrics.com/support/survey-platform/survey-module/block-options/question-randomization/)
sets the block’s page boundaries even when the survey has a different page limit.
When every candidate appears, balancing membership requires no counter. EDSL
shuffles each full pool independently in its own slots. For example, a
uniform subset that presents all 43 candidates can share a four-item page
layout with fixed instructions. Each draw fills the random slots and leaves
the instructions at their original page positions. The import report
records a second pool under `other_pool`. A full matrix statement shuffle also
keeps every row, even if the editor retained the even-presentation flag.
Interleaved pools, partial mixed draws and shuffles that cross an answer
dependency remain under review.

For an unlimited single page with a full shuffle, the importer binds a lone
trailing timer from the block even if the saved order omits it. This assumes
the timer was appended after the order was saved. The layout must account
for every visible item and contain no excluded questions or manual breaks.
The importer never moves a timer from a page of its own to a different page.

When a source question expands into several EDSL questions, a full shuffle
can move the rows together. For instance, a multi-row slider or a set of
text boxes stays together on a shared page or occupies one complete page.
The importer uses native block order for adjacent units. A separate slider
row shuffle can still reorder rows inside that unit. Layouts that split a
unit across pages or draw only some multi-row questions require review.

A branch can copy a submitted numerical text entry into a field and
compare it with another numeric field. This includes amounts selected by
an earlier randomizer. The source entry needs a unique placement. The
importer checks both operands at each comparison. A skipped write keeps
the previous value. Blank operands fail ordered comparisons, while zero
remains a number. Free text, mixed text codes and ambiguous source visits
still require review. Rehearse the [sampled price example](../../skills/edsl-surveys/references/sampled-thresholds.md).

For integer sliders, an embedded calculation can add and subtract rows
and integer constants, then divide the parenthesized sum by a positive
integer. Each `ChoiceNumericEntryValue` locator binds to its authored row
ID. A bare missing operand in this calculation contributes zero. To
require complete answers, screen for missing rows first. Inspect
`slider_field_write.row_inputs` in the report and test both sides of the
cutoff with the saved row names. The importer rejects unknown rows,
nonpositive divisors and unsupported operations.

With even presentation and an allocation scope, a partial sample of
several questions can occupy consecutive positions on one page or an
entire bank with one question per page. Each candidate needs one native
question. The reservation at entry chooses the IDs. A full permutation
orders them. Skip rules remove the unreserved IDs. A section shuffle moves
the gate with its bank. Inspect `sample_size` and `companion_order` in
`balanced_page_sample`.

If fixed questions or page breaks interrupt a balanced sample, the importer
can reserve once at the first page and use a different slice in each run
of consecutive slots. Check `balanced_slot_sample` in `data.allocations`.
Each run has a zero-based `offset`, a `count`, a permutation name and a
`members` mapping from source IDs to question names. The native bank has
one copy per run. Only the assigned copy can display. Use the saved IDs
and the run mapping to recover answers, including optional blanks.
Test that the same question never appears twice, that the fixed items
retain their authored positions and that timers follow source slots.
The first page must contain a sample slot. Eligibility filters, mixed
pools and sampled timers require review.

For a single-answer Likert grid with `EvenPresentation=false`, EDSL can
sample rows without replacement. For example, a respondent can rate ten
statements from a pool of thirty. The importer saves the random fractions
and selected IDs in background questions before the page. Fixed rows keep
their slots and never enter the pool. This draw uses no shared state.

Inspect `data.matrix_row_pools` in the CLI output. The `question` field
names the saved membership result and `rows` maps source IDs to answer
keys. If row 12 is selected, its answer uses `row_12` at any position.
An optional row can be displayed and left blank. Use membership for
Displayed and NotDisplayed, and the submitted answer for scoring, piping
and tests of a specific cell. Reopen the page and check both the selected
set and the order. A missing advanced layout still requires review.

For an explicitly uniform horizontal slider subset, the importer saves
one random number per selected row and a computed list of source IDs.
Each draw removes its row from the pool. The page shuffles the controls
independently and skips rows outside the sample. No allocation scope is
needed for this draw. A following `NotDisplayedChoices` slider can reuse
the complement when both questions occupy consecutive single-question
blocks under the same ordered parent. Leaving a visible slider unanswered
does not move it to the second page. Inspect `uniform_slider_subset` and
its optional `not_displayed` mapping in `data.slider_row_pools`.

### Repeat displayed slider rows

A simple `SubSet` with an explicit uniform draw and a complete ordered
bank can use the same membership mechanism. A later `DisplayedChoices`
slider can reuse it when the source block precedes the follow-up on
every route to that block. The follow-up may sit inside a subsequent
branch or allocation. Each entry in `data.slider_row_pools[].displayed`
records its own response names by source ID. A skipped branch shows
none of its rows. Each page retains its own timer, scale and starts.

The locator specifies membership. In the absence of a separate ordering
policy, the importer repeats the source permutation with `follow_order_of`.
Confirm that order against the author's design. An independent draw on
the target or a source in an alternative branch remains under review.

An advanced permutation with explicit `Undisplayed` IDs keeps those rows
permanently skipped and outside the shuffle. See `hidden_slider_rows` in
the same receipt. A single uniform question slot on a timed page can
choose an entire bank of sliders. Fixed neighbors and the timer stay on
that page. Missing or overlapping IDs still require review.

For a static Likert or horizontal slider bank, an evenly presented
`RandomSubSet` reserves the sampled IDs on entry to the ordered page.
Pass `allocation_scope` and a stable respondent ID. Inspect the
`balanced_matrix_subset` or `balanced_slider_subset` assignment for
`rows`, `sample_size` and the gate question. A grid can include fixed
rows outside the sample. A slider bank uses one numerical control per
row with skips and an independent fixed-slot permutation. The importer
requires a complete, disjoint inventory. Missing IDs, active scale
reversal, conditional rows and mixed fixed and sampled slider slots
still need review.

When an edited Likert grid has a retired fixed ID, the importer checks
the complete numbered `ChoiceDataExportTags` mapping. Every pool ID must
still match its export number. Only a unique mapping covering every row
and every slot can recover the fixed rows. Inspect `fixed_export_ids` in
the allocation entry and compare both the order and the row labels with
the original questionnaire. A complete live layout takes precedence.

Several fixed timers can refer to the same randomized page. The advanced
layout overrides manual breaks. Each timer retains its key and source ID.
Conflicting controls or clocks still require review.

A single `RandomSubSet` slot may sit between fixed pages. The importer
divides the authored slots into pages before expanding the candidate bank.
The draw runs immediately before the page containing that slot, after any
earlier fixed pages. Uniform draws use a native random question. Even
presentation uses a shared-state allocator and requires an allocation scope.
Only the selected candidate is shown. Each source question must appear
exactly once across the fixed positions and candidate list. Timers cannot
be candidates. A timer alone on a fixed page keeps that page before or
after the sample, regardless of which candidate is drawn.

A one-page full shuffle can contain slots left over after deletions. EDSL
shortens one contiguous run of shuffle slots when the surviving pool and
fixed items cover every question exactly once. An extra pool ID must be
absent from the export or belong exclusively to inactive Trash. A reference
to another live block, a missing live member, or a split pool requires review.
The original block stays in the report.

For a horizontal slider or bar, a missing `SliderStartPositions` table
starts at the minimum. If `CustomStart` is active and the table omits an
individual row, the visual handle still starts at the minimum but keyboard
input starts at the midpoint. See [browser measurements](https://github.com/expectedparrot/osf-qsf-search/blob/main/question_progress/slider_start_replay.csv).
Inspect `questions[].midpoint_keyboard_starts` for the original row ID
and the saved answer name. Neither start supplies a submitted response.
A conflicting default or a midpoint between selectable steps needs review.

When an archived slider has a row shuffle, its archive survey groups
the rows on a dedicated page and draws their order independently of the
live survey. Use the archive's Humanize settings when reopening that bank.

A full slider row shuffle can likewise retain surplus slots. EDSL checks
the live rows against both the authored order and the shuffle pool. A lone
remaining row stays in place. For a single horizontal slider or bar with
only spacing in its stem and row label, including a plain `<br>` after a
font-size span, the numerical question uses its range as an accessible label.
Humanize sets `format.show_prompt` to `false` to keep the visible prompt
blank while preserving the slider captions. Check the preceding stimulus
and supply relevant context to model respondents.

For one question per page, a narrowly defined `Advanced` layout also maps to native APIs:
the entire block must belong to one `RandomizeAll` or `RandomSubSet` pool,
`FixedOrder` must consist solely of the matching random placeholders, and
`QuestionsPerPage` must be 1. These layouts use `randomize_question_order()`
and, for a smaller subset, `sample_questions()`. For sampling, every source question must
produce exactly one native question. Source page breaks are replaced by the
explicit one-question-per-page layout. Each eligible question keeps a singleton
display group, so Humanize can serve the sampled pages in their drawn order
and preserve other grouped pages and timers in the survey. The configuration fields follow the
[Qualtrics block-options schema](https://developer-docs.qualtrics.com/docs/public-api/surveyDefinitions/schemas/block-options/).

The report's `assignments` records successful mappings with their source IDs,
native policy names, members, and sample sizes. Policies persist in the saved
Survey. Local model runs record `randomization.planned_block_order`,
`randomization.planned_question_order`, and `randomization.exposure_order`.
The native policies currently require local EDSL execution; full remote job
offload and Humanize reject unsupported policies.

A uniform question sample can move with its enclosing section if every
candidate stays inside that section. Samples across sections, multiple pools
that each need the survey-wide sampler, and ambiguous page layouts still
require review. Native routing and dependency validation may reject an
otherwise recognized layout. A rejected mapping leaves the policy and pages
intact. These findings retain source IDs and settings. A draft may include
alternatives in source order without allocation.
Use `--strict` to prevent saving it with unresolved findings.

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

### Missing slider IDs shared by branches and prompts

Run `ep surveys import-qsf study.qsf -o draft.ep` and inspect
`data.slider_sources`. A record appears when a branch and a prompt
both read a numeric row from an absent question. Check the listed
flow IDs, prompts, languages and row against the original design. An
export tag or similar label alone cannot confirm the intended question.

For `missing_slider_threshold` in `data.inactive_branch_sources`, the
source has no definition or placement for the numeric row. An ordered
comparison requires two numbers. It fails even at a threshold of zero.
The importer checks that the field starts at zero, that only this branch
can set it to one and that every message using the missing amount requires
one. Those visits retain their guards and show a blank amount if inspected.
Check `threshold`, `flag`, `write_flow_id` and `prompt_visits` against the
saved results. A similarly named slider can change who qualifies.
Use `--slider-sources` only for an intentional, confirmed change.

Copy only the records you can confirm to a JSON object keyed by missing
QID. Keep the source digest and every locator. Set `replacement_qid`
to the confirmed single-row horizontal slider with the same row ID.

```sh
ep surveys import-qsf study.qsf --slider-sources approved.json -o repaired.ep
```

In Python, pass the same dictionary as `slider_sources` to `import_qsf`.
The importer edits a working copy and keeps the original in `report.source`.
A stale digest, a mismatched locator, an existing source or another
unrecognized use of the missing ID prevents the repair. Translated
question text with the same pipe or the legacy spelling
`ChioceNumericEntryValue` is included in the record. Check translations
separately before publication. Replay values below, at and above the
threshold, and check that inactive copies cannot supply a stale answer.

### Qualtrics page timing

A Timing item belongs to its source page. The import report lists each placement
in `page_timers`, with the source QID, export tag, block, flow and page number.
If the QSF supplies an empty or whitespace-only export tag, the importer
preserves it. Coopr uses the source QID for exports, such as
`timing.QID19_PAGE_SUBMIT`, just as it does for duplicate tags. A missing
or non-string tag still needs review.

If a fixed page contains only an unconditional Timing item, EDSL preserves
the page with an empty `SurveyMessage`. The report's `standalone_message`
names that group’s only member. A skip on the preceding question can create
this boundary even without a saved page break. Humanize shows the page with
the original clock and navigation settings. A hidden clock with a minimum
duration can leave the respondent looking at a blank page until Next unlocks.
Preview this route before launch. An unmapped neighbor, a conditional clock
or an unresolved layout still requires review.

For a mapped placement, `timer` identifies the EDSL question group, the selected
metrics and their source choice IDs. It preserves minimum and maximum durations,
clock visibility, and a single page-submit-below-threshold exit to end of survey.
For `PageTimer`, `I` and `D`, paired positive input dimensions have no text box to resize.
Inline text placement on a hidden clock also leaves the timing controls unchanged.

Use the companion `humanize_schema` with the imported survey to collect these
measurements in a browser. It requires the EDSL Humanize page timer schema and a
Coopr deployment that implements it. A standalone EDSL model run has no browser
timing measurements. An unresolved placement has a `reason` and the report's
companion schema is `None`; resolve the source layout or controls before deployment.
Unplaced timing definitions do not create a page.

For a reused block, open the JSON file at `data.report.path` and check
every pair of `qid` and `flow_id` in `page_timers`. Resolved visits keep
their own group, timer key and
`timer.source.placement` even if a sibling depends on an unresolved branch.
A valid timer at one visit does not make the complete schema available.
Resolve the branch, import again and verify both visits. Duplicate flow
IDs or inconsistent source pages cannot identify distinct visits.

An unused block can contain a display that references a Flash library
object. With `include_archived_questions=True`, inspect the archive
question's `archived_flash_object` or the CLI's `data.archived_flash_objects`.
The importer requires matching file URLs, dimensions and quality in
the object and its fallback. It keeps that metadata and an inert notice
in the archived survey, with the original page timer where available.
The importer never fetches or runs the object. Replace the activity
and replay the page before reusing the block. This conversion is unavailable
for live displays.

Several unconditional timing items can measure the same visible page.
Each keeps its own source QID, export tag, metric list and key. The browser
uses the first key for a single visit and applies the compatible controls
from all items. For example, one item can show a countdown and another can
set the deadline. Coopr checks the submitted visit once and records each
item's requested metrics under its own key. Repeated source IDs on a page,
conflicting deadlines or displays, and independently conditional timers
still require review. This behavior requires a Coopr build that supports
shared page measurements.

When timers share one page, manual submission must satisfy the longest
minimum. Keep each source QID and its own metrics. Conflicting deadlines,
cutoffs or visible clocks still require review.

For legacy I and D selectors with a matching count direction and no
`ShowTimer`, EDSL assumes the clock is hidden. This follows the
[Qualtrics timing default](https://www.qualtrics.com/support/survey-platform/survey-module/editing-questions/question-types-guide/advanced/timing/).
Check this assumption against any surviving preview. The import report
records `visibility_default`. Only `MaxSeconds` sets an automatic deadline.

A visible PageTimer with an explicit zero origin and no direction needs
review on a live page. A deleted or unplaced template keeps `clock_input`.
Pass `clock_direction="up"` for elapsed time or `clock_direction="down"`
for a countdown starting at zero when restoring it. Check the source
before choosing a direction. This choice leaves the deadline unchanged.

An unconditional timer on a page of conditional prompts runs only when the
respondent sees the page. For example, two treatment arms can see different
prompts while a control arm skips the page with no wait and blank timing fields.
The import report flags these placements with `skip_if_empty`. This requires
translated display rules based on earlier answers or known assignments.
A timer or browser capture with its own condition must still match the prompts.
The joint coverage check considers up to 4,096 combinations of known field
values. A value computed by a draw inside a branch can carry an earlier
assignment forward or be blank. Test which prompt appears after each draw
and when all draws are skipped.

For pictures inside static display text (`DB/TB` or `DB/PTB`), supply the
original files through `graphics` by ID or exact URL. The importer binds
the entire supported fragment to ScenarioList files, preserves image sizes
and order in Humanize and reuses a file when the same picture recurs.
Check for `Media` diagnostics if any reference or formatting is unresolved.
The importer never fetches an image from the source URL.

On a fixed page, a single timer between a stimulus and an unconditional
question measures the group submitted before ordinary feedback. Both the
stimulus and the question belong to that visit. Check the bound group even
when the feedback shares the same exported page number.

When each option of a single-choice question leads to a different follow-up
after submission, the decision and follow-up occupy separate pages even if
the QSF omits the page break. Either stage or both can have a timer.
A timer placed immediately after the choice measures only the decision.
Live follow-ups that change on the same page keep the original page timer. A respondent
who skips an optional choice or dismisses its reminder skips the second stage.

### Reusing a question stem across randomized blocks

`${q://QID7/QuestionText}` names the definition of QID7. EDSL expands a
unique, static stem in prompt text without creating a dependency on an
answer. The original export remains in `report.source`. The importer leaves
references in attributes and comments alone. Nested pipes, dynamic source
text, ambiguous IDs and missing images still require review.

For a source stem with a raster, supply `graphics={url: file_store}` to
`import_qsf` using the exact URL. A Qualtrics library image can also use
its image ID. EDSL attaches the same file to the original and copied prompt
through the returned ScenarioList. Supported styled messages use Humanize
prompt content. Check the native Markdown layout when media and prose mix.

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

### Graphic rating bars and gauges

An SS bar with consecutive numeric choices from 1 through 5, 7 or 9
becomes an integer numerical question. Humanize uses `bar` for horizontal
scales and `vertical_bar` when Direction is vertical. A text bar without
Direction needs explicit top and bottom numbers in the prompt. The vertical
`Bar9Text_Legos` variant needs all eleven ticks from 0 to 10 and uses
`stacked_bar`. Only complete identity recodes are accepted. The CLI reports
the appearances and bounds in `data.vertical_ratings` and
`data.archived_vertical_ratings`. See
`ep skills show edsl-human-survey --reference references/vertical-ratings.md`.

For vertical bars and thermometers, left and right prompts use scoped CSS
and can wrap on small screens. The importer keeps an inline PNG in
the scenario attachment and preserves a Qualtrics HTTPS library image as a
remote Markdown image. Check that the remote image remains accessible before
fielding. The `Gauges` scales `Thermometer` and `TenGauge` require exactly
eleven choices in order from 0 through 10. Humanize uses `thermometer` and
`gauge` slider appearances respectively. The respondent must interact to
select a value, including zero. A blank source heading uses a range label
for screen readers and model interviews. The graphic is a native rendering.
Review any stimulus that depends on the exact Qualtrics artwork. Custom
scoring still needs review.

For grade sliders, the [Qualtrics guide](https://www.qualtrics.com/support/survey-platform/survey-module/editing-questions/question-types-guide/specialty-questions/graphic-slider/)
describes low-to-high codes 1–5 and 1–13. The importer maps the ordinary
scale from F to A. For `GradingScalePlusMinus` it assumes F followed by
minus, plain and plus grades for D through A. Check the full mapping
in `data.slider_value_labels` against the codebook. Humanize uses
`use_value_labels` for both the visible readout and accessible value.
The numerical answer remains the code. Earlier submitted choices can
fill the prompt.

The archive also keeps two kinds of discarded graphic sliders in
`data.deleted_ratings`. A deleted Bar9 with eleven explicit ticks keeps
0 through 10 and its original scale name. A deleted gauge with a link
to all rows of another discarded slider keeps one gauge, the source ID,
the locator, row labels and required scenario fields. Review these editor
settings before reuse. Neither ambiguous combination is inferred on a live
page. Ordinary archived sliders can copy all displayed rows when the source
has no filters or hidden rows. A full positional shuffle of those copies
uses a native permutation on a single page with stable row names.

### Human verification

When a referenced block contains a Qualtrics CAPTCHA, the import report records the
source question ID, selector, and block location. The CLI writes the report and
returns exit code 5 before exporting a survey. `Survey.from_qsf` also raises in
both import modes. Use `import_qsf` to inspect the partial mapping. For standard V2 and Captcha selectors the report includes a survey message at the
source location and a companion `humanize_schema` that enables Cloudflare Turnstile.
Review the source wording and routing before sending the pair to a Turnstile-enabled
Coopr deployment. Require a complete schema before publishing:

```python
report = import_qsf("study.qsf")
if report.humanize_schema is None:
    raise ValueError("Translate the outstanding CAPTCHA findings before publishing")
report.survey.humanize(humanize_schema=report.humanize_schema)
```

A legacy V1 image challenge may ask a respondent to type characters from
a picture. For recognized static English prompts the importer replaces
the transcription request with a verification instruction and removes
obsolete image refresh hints. It retains the surrounding text. Check
`verification_prompt.original` and `verification_prompt.replacement` in
the corresponding row of `report.questions` or the saved CLI report.
Turnstile replaces the old challenge. It cannot reproduce the old image
or collect a transcription. Confirm the wording before publication.

Unrecognized V1 wording, other legacy selectors, custom validation and
scripted challenges require manual translation. The import report keeps
these source IDs and settings for review.

### Balanced one-of-N blocks through shared state

```bash
ep surveys import-qsf study.qsf --output balanced.ep --allocation-scope bakery-pilot --strict
ep agents create --from-csv respondents.csv --output respondents.ep
ep run --survey balanced.ep --agent_list respondents.ep --model test --local --output pilot.ep
ep results state --file pilot.ep
```

`respondents.csv` must supply a nonempty, stable text `respondent_id` trait for
each respondent. The Python equivalent is
`import_qsf(source, allocation_scope="bakery-pilot")` or
`Survey.from_qsf(source, allocation_scope="bakery-pilot", strict=True)`.
Without a scope, balanced flow still produces a review finding.

This maps a randomizer selecting one of at least two direct blocks with
`EvenPresentation=true` to `balanced_allocator()`, a serializable
shared-state Machine. At randomizer entry it atomically chooses a least-assigned
alternative, uses a saved seed to break ties, and records the respondent's choice.
It then reads that choice into a compute question and routes to the chosen block.
Repeated respondent IDs retain their allocation without increasing counts,
including across models, iterations, and resumed jobs. For equal initial counts,
allocation totals differ by at most one. Concurrent arrival order can change
individual assignments while preserving that invariant.

When a balanced draw assigns literal embedded fields, the assignment report
maps each original field name to its generated compute question. For example,
`plan["fields"]["aid-type"]` and `plan["fields"]["aid type"]` refer to
distinct questions even if the names normalize to the same identifier.
Piped prompts and branch tests still use the original names. A field that
cannot be a Scenario column can use this route with an allocation scope.

An unconditional balanced pick-one can assign static stimuli in the same
row as a routing field. All alternatives must write the same keys. Use
`graphics` to supply every raster and `allocation_scope` to reserve one row
per respondent. The report lists the display keys in `prompt_fields` and
the original assignment values under `alternatives`. The survey reads the
reservation once and uses the saved index in every later prompt. A separate
ScenarioList carries the reusable FileStores.

A display message can also introduce a fixed image sheet before a draw.
Supply all of its images using the same graphics map. Fixed and selected
instances of the same image share the same Scenario column.

A field can contain passive inline emphasis or an image sheet with equal
dimensions across arms. The sheet preserves row order, repeated images
and uniform pixel widths. Multiple columns require a display message.
The same six-digit background color on each arm of a highlighted
passage becomes question-scoped Humanize CSS. Incomplete graphics, mixed
image and text fields and conflicting styles need review.

A balanced draw or later branch can write a label containing plain text
and simple `<b>` or `<strong>` runs. Keep the original string for equality
tests. In a matrix, the row or scale template decodes entities and removes
bold tags to produce the plain answer key. The importer checks for blank
and duplicate keys after this conversion across the possible assignments.
Images, nested tags and dynamic markup in labels still need review.
Preview each arm on a narrow screen before launch.

A balanced alternative can start with one or more assignments that read
an earlier field with a known set of values. For example, two arms can
copy different prior ratings to the same field. The allocation selects
both the treatment label and the corresponding rating. The assignment
report lists the earlier compute questions in `field_inputs`. An arm cannot
read a value assigned inside the same draw.

For a static single-choice question, `ChoiceGroup/SelectedChoices` copies
the label. `SelectedChoicesRecode` uses the explicit `RecodeValues` entry
for the original choice ID. The importer requires a complete integer code
map and unique labels. It preserves text codes such as `007`. A skipped
or unanswered question contributes an empty string.

A web service remains a review finding. An explicit version-zero
`ResponseMap` with independent field targets permits analysis of other
field assignments. A missing map or a conflicting target prevents this
inference. The importer never calls the service.

For a root request with a flat response map, an immediately following
branch can compare the supplied result to a text code. The report records
`service_scenario_input` with the flow ID, provider keys, scenario columns
and reader questions. In addition to fixed inputs and immutable contact
fields, the importer recognizes version-zero flat JSON requests with
whole-field inputs and session-IP lookups with static headers. Ambiguous
writers, other chained calls and unrecognized request formats still need review.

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

For a balanced subset of disjoint embedded-field writes, the importer retains
any preceding root literal defaults and calls `balanced_allocator(sample_size=k)`
at the draw. If the draw is the only writer, an unselected field is blank.
The `balanced_subset_writes` entry lists these fields in `blank_defaults`.
Conflicting writers or case aliases require review. Each selected element receives one count. The saved allocation
question lists its zero-based arm IDs between vertical bars (for example,
`|2|0|`). A following draw can shuffle guarded blocks when the known field
values prove that its requested count equals the number of eligible branches
for every respondent. Each eligible branch then appears once, with its blocks
and page timers kept together.

A root shuffle can run several of these balanced subsets in any order.
Every child must run, with disjoint fields across all alternatives and
draws. Each child has a separate allocator, a `parent_flow_id` in
`data.allocations` and a block containing the reservation and computed
fields. Run `ep skills show edsl-shared-state --reference references/independent-samples.md`
to build and rehearse this design.

A single Embedded Data element can assign the same routing field several
times. For plain unconditional string assignments, one compute question
per entry preserves the written order. Later branches read the last one.
For example, setting `group` to `A` and then `B` inside the only child of
a randomizer sends everyone to the B branch. To assign people to A or B
at random, give the randomizer two children, each with one assignment.

Inspect `data.sequential_writes` for the source flow ID, zero-based
`entry_index`, `entry_count` and computed question names. Confirm the
author intended successive writes, especially when this makes other
allocations unreachable. The importer checks the other writers of that
field as well. Scripts, ambiguous spellings and dynamic expressions
prevent this inference.

A full shuffle can also mix ordinary blocks and literal field writes
when each field has a single writer and no sibling reads it. Each write
moves with its own hidden block. If an enclosing branch skips the shuffle,
the field resolves to blank. Check `data.shuffled_literal_writes` and run
`ep skills show edsl-surveys --reference references/shuffled-page-fields.md`.
Partial draws and reads whose values depend on sibling order require review.

A branch inside a full shuffle can also ask a matrix or choice question
and then conditionally save a flag. Inspect `data.shuffled_checks` for
the block, field names and source flow IDs. The check moves with its
question. A skipped check forwards the previous field value. A write
that continues the interview needs a single writer within the shuffle
and no readers there. On a terminal path, only the first reached stop
saves its own exit fields. A deployment URL can remain unresolved while
the marker and response flag still move with the block.

A passive completion counter may use a final unconditional field value
that replaces earlier screening codes. This requires a known last write
after all pages, no automatic quota stops and explicit quota exclusion
on every early exit. Verify that the normal path counts once and that
each excluded path stops before the counter.

For example, suppose two of four arms set a different flag to "1" and the
next draw requests two branches, one per flag equal to "1". Although any
one flag can be blank, exactly two branches are eligible. The importer
counts matches with all defaults, then checks that choosing any one arm
changes the count by the same amount. It does this separately for each
independent subset. A duplicated condition or missing branch that makes
the total vary prevents this translation.

**Counting contract:** these are reservations made on reaching the randomizer,
not confirmed browser displays or completed responses. A respondent who stops
after allocation still counts; someone who stops before the randomizer does not.
Counts start at zero; the importer does not restore Qualtrics' historical counts.
The scope flag explicitly opts into these semantics. They are an EDSL allocation
policy, not a claim to reproduce Qualtrics' undocumented failure/retry behavior.

The CLI receipt's `allocations` and report's `assignments` record the state ID,
scope, respondent trait, allocation question, alternative-to-question mapping,
and counting basis. The allocation answer records the decision; Results retain
shared-state events and snapshots separately from question exposure and answers.
Missing or invalid respondent IDs cannot enter an alternative.

Each imported randomizer receives its own saved state identity. Reuse the same
Survey package **and its backend** to continue allocation; a fresh import starts
a new ledger even with the same scope name. Local execution uses the existing
SQLite backend under the system temporary directory's `edsl-shared-state` folder.
The Survey package contains the machine definition and identity, not the live
ledger. Preserve that database or configure a durable backend for long-running
studies; copying the package alone to another machine does not transfer counts.
Local model execution and local Coopr Humanize interviews have exercised the
allocator. In a two-of-four Humanize survey, each completed respondent's export
contained the eight page times for their assigned blocks. Leaving at consent
consumed no reservation.

A survey-wide `ResponseSummary` with ordinary inherited exits enables
`survey.show_response_summary`. The [Qualtrics completion settings](https://www.qualtrics.com/support/survey-platform/survey-module/survey-options/survey-termination/)
distinguish this printable post-submission copy from a confirmation before
submission. Inspect `data.show_response_summary` and test both completion and early termination.

An advanced redirect exit with `ResponseSummary=Yes` and `ConfirmResponseSummary=Yes`
gets a separate review message under the same guard as the stop. Supply
`completion_messages={library_id: {message_id: "Check your answers."}}` using
`ConfirmMessageLibrary` and `ConfirmMessage`. Missing text remains a finding.
The browser submits before following a static HTTPS redirect. When confirmation
is off, a deployment-specific redirect can instead use a receipt on the
internal completion page. Combining a post-submit receipt with an automatic
external redirect still requires review.

For a checkbox matrix, a cell test checks membership within the addressed
row. Column counts on filtered matrices use the current visibility rules
and stable row keys. An old answer for a hidden row cannot affect the count.
An unvisited matrix fails a comparison with zero as well.

A pick-one draw can wrap a single embedded-data write in each group. The
same group can assign several related values. A balanced draw at entry can
use a balanced ScenarioList. After a respondent page, supply an allocation
scope and inspect the shared-state allocation. It lists the original group
IDs and the complete field tuple for each arm. Field spellings such as
`time` and `TIME` can refer to different values. Test them together.

A recap may list adjacent selected answers from mutually exclusive questions
with write-ins. If one missing reference occurs inside the list and every
option of a required single choice already has a distinct submitted source,
the importer leaves that reference blank and reports `RedundantChoicePipe`.
Check `data.redundant_choice_pipes` for the missing ID and the option-to-source
mapping. An incomplete set, ambiguous gate or missing reference on its own
still needs review.

For a message or form that shares a fixed page with its source text entry,
inspect `data.blank_entry_pipes`. Each source is a question ID for a single
entry or a question ID and field ID such as `QID7/3` for a form. [Qualtrics page breaks](https://www.qualtrics.com/support/survey-platform/survey-module/editing-questions/add-page-break/)
determine when the entry is available. The importer preserves a blank in
the prompt and records an `UnsubmittedEntry` finding. Showing a form through
in-page display logic does not submit the earlier entry. Move the prompt to
a later page in the source to show the submitted value.

A balanced draw can mix a group that sets fields with a control block that
leaves them unchanged. For example, if a treatment group starts by assigning
`Person A`, its prompts can use `${e://Field/Person%20A}`. An alternative
without that assignment retains the incoming scenario value. A group can
also consist entirely of field assignments. It consumes one reservation and
adds no respondent page. The report preserves the original field names and
identifies the write steps in `fields_flow_ids`.

A balanced group can also end with one or more literal embedded-data writes.
EDSL reserves the selected group with the shared-state allocator when the
respondent reaches the draw. The group's pages read the incoming field values.
After those pages, background compute questions apply the selected group's
writes in source order. A skipped draw or an arm that omits a field carries its
incoming value forward. The allocation receipt lists the source write IDs
for each alternative.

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

A balanced arm can contain ordered groups, another scoped one-of-N block draw,
or a shuffle that presents every child block. Each reached inner allocation
keeps its own ledger. A full shuffle behind a translated branch preserves its
page order for respondents who enter. Draws with different eligibility conditions
require review when the eligible count can exceed the requested subset size.

A later branch or display condition can test whether the respondent saw a
question, a fixed choice, a text entry or a single slider row. The importer
uses the source placement, translated conditions and recorded draw to evaluate
`Displayed` and `NotDisplayed`. A blank answer can still come from a visible
question. If a parent branch skipped a nested allocation, none of that draw's
alternatives were displayed. An earlier jump, a script, a repeated question
or a dynamic choice list can make exposure uncertain and require review.

For a single-answer Likert matrix, `SelectableChoice/rowID/answerID` addresses
the source IDs even when the statements are shuffled. The rule tests the row
and option labels stored in the answer. A missing row satisfies neither a
positive nor a negative cell test.

A flow branch may also test whether a particular choice was selected on an
earlier conditional page. The source must have a known position and a mapped
choice ID. Skipping the source page or leaving its question unanswered makes
the positive selection test false. A later branch can therefore gate a timed
page on the submitted choice. This also works for a choice hidden by a
translated display condition. Within the same branch, a nested decision can
test either `Selected` or `NotSelected` after an earlier block that presents
every question. Reusing the block in another branch reads that visit's own
answers. A skipped source outside the branch cannot establish a negative test.

For ordinary display logic inside a branch or selected group, a positive
`Selected` test can use a choice from a directly preceding sibling block.
The source must be unconditional within the arm and its block must submit
all questions. A later copy of the same pair of blocks reads its own
answer. A skipped arm cannot supply an answer to a sibling. Same-page
conditions, negative tests and sampled controllers need separate evidence.

Multiple-choice labels and matrix rows can combine fields assigned together.
For example, two treatments can swap the labels "red" and "blue". The importer
checks each actual assignment for blank or duplicate labels. It checks all
combinations across independent draws. A later overwrite breaks the link to
the original assignment for that field. If a label cannot be verified, the
source reference stays visible for review.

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

### Route on a rounded random value

For `$e{round(${rand://float/0:3},2)}`, the importer creates a
`QuestionRandom` followed by a `QuestionCompute`. A single saved unit draw
is scaled to the interval and rounded half up to two decimal places.
For example, 0.735 produces 2.21. Values near each endpoint can round
to that endpoint. The resulting prices do not all have equal probability.

Inspect `data.rounded_draws` in the CLI result for the source field,
minimum, maximum, precision and both question names. This supports
independent root declarations with literal bounds and zero to eight
decimal places. A slider can compare its submitted row to the saved
value and show both amounts later.

When several treatment branches reuse one slider, the importer checks
the joint assignment rows to establish that at most one copy is active.
The comparison and prompt both check the current assignment. If neither
copy is active, the comparison is false and the displayed amount is blank.
Missing question IDs and overlapping visits still require review.

If a root embedded-data field draws a random integer and later copies
itself unchanged, the importer keeps a single draw. The `random_integer`
assignment records the later flow ID in `preserved_by`. Both declarations
must contain just that field, with matching types and no other writers.
For a completion code, check that the last page displays the saved value.

A Qualtrics sum such as `$e{ ${e://Field/points} + ${gr://SC_a/Score} }`
can combine integer values assigned by prior steps with additive category
scores. Every operand must be mapped, including the default value of any
conditional field. Unknown categories and unsupported arithmetic stay under
review.

Inside branches, `conditional_calculated_write` records a hidden compute for
each field. For example, `$e{3*${gr://SC_a/Score}}` triples a category score
from earlier, uniquely placed graded questions. A later step can add a
decimal constant or another known field, as in
`$e{${e://Field/total}+${e://Field/bonus}}`. A skipped step keeps the previous
value. An unassigned operand leaves the sum blank. Dotted field labels stay
in the assignment record and use generated names in saved rules.

An update such as `$e{50 - 25 + ${q://QID3/ChoiceNumericEntryValue/1}}`
uses the submitted value of slider row `1`. Check
`data.conditional_slider_updates` in `ep surveys import-qsf`. Each
`answer_inputs` entry maps the source locator to the earlier numerical
question. The importer requires a uniquely placed, required, whole-number
slider with fixed rows and a bounded range. It checks each intermediate
sum and keeps up to 256 possible results. The skipped branch retains the
last payment. Test below, exactly at and above the decision threshold.

The importer enumerates decimal sums as text, with at most four fractional
digits per operand, 1,024 input pairs and 256 possible outputs per sum.
It leaves ambiguous reads after a sibling write, repeated graded questions
and unsupported formulas for review. A numeric test with a possible blank
stays under review when treating the blank as zero could make the test pass.

A one-of-N draw with equal selection probabilities can choose a group of blocks
or another supported draw. The selected group preserves its internal order. A
full shuffle can include these draws alongside branches whose conditions are
known before the shuffle starts. The respondent visits each eligible child
once, and a nested draw executes when that child is reached.

A top-level text or nominal recipient declaration reads from the respondent's
EDSL scenario when the flow reaches it, including after a page or alongside
other embedded-data entries. Later branches can use that value. For example, attach
`survey.by(ScenarioList([Scenario({"site": "salford"})]))` or pass the same
scenario list at Humanize launch. A missing or null field supplies empty text.
The import receipt names the source key and its compute question. The importer
recognizes a single declaration with no interfering field writer and supports
empty checks and equality or inequality with literal text labels or canonical
nonnegative integer codes. Codes compare as text, so a supplied `"01"` is
distinct from the authored code `"1"`. This also
lets a full shuffle filter its conditional children on an incoming site code.

A custom field named `site` with the exact value `${e://Field/site}` also
reads the incoming `site` scenario value when this is its only declaration
and a branch tests it. A reference to another field or a later rewrite
requires separate handling. If the import already provides scenario rows
for images, retain those columns when adding recipient values.

### Use responses from an earlier survey wave

A top-level Qualtrics panel Authenticator may have one embedded-data
child containing recipient fields and constants. For this form the
importer records a `panel_lookup` assignment, a compute question and a
stop rule. The `Authenticator` diagnostic stays open. No panel, login
form, identity matching, attempt limit or session recovery is imported.

Have the panel provider verify the participant and supply the matched row.
Use the assignment's `verified_field` and `recipient_fields` to construct
a scenario. The check runs where the lookup occurs in the original flow.
Only Boolean `True` allows subsequent pages to run. A missing flag,
`False`, the string `"true"` and the number `1` all stop the interview.
A positive scenario flag alone cannot authenticate a participant.

The importer reads declared text fields used in later routing or prompts.
For a source that uses a single period as a missing-value code, `"."`
is distinct from empty text. Review any remaining answer labels or pipes
separately. The original panel settings stay in the source report.
Nested lookups, session resumption and ambiguous writes require manual review.

### Check clocks at automatic page boundaries

For fixed source order, the survey-wide `QuestionsPerPage` limit applies to
source questions before one question expands to several inputs. A timer
alone after this split uses a blank navigation message, like a timer after
an explicit page break. Check `source_page` and `standalone_message` in
the timer receipt and preview the page in Coopr.

### Route through a panel section

For a root panel that encloses pages, inspect `data.panel_sections` from
`ep surveys import-qsf`. Each entry identifies the original flow step and
the scenario key in `verified_field`. The external provider handles identity
checks, retry limits and retakes. Supply the final outcome as a trusted
Boolean in each respondent's scenario. Never pass it in a respondent URL.

* `True` enables the protected pages. For a contact field in `scenario_fields`,
  a supplied replacement applies from this point forward. Omitting the
  replacement keeps the old value. Supplying empty text clears the field.
* `False` keeps the earlier contact values and skips the protected pages.
  Later public pages remain available. If `terminal` is true, the survey ends.
* Missing or malformed outcomes stop the interview at the check. Treat them
  as a provider configuration error.

### Verify a contact after conditional assignment

A panel can be the last step of a branch. For example, eligible respondents
draw a balanced treatment and a code from that treatment's pool, then
verify their panel membership. The report gives the enclosing branch in
`branch_flow_id` and its skip expression in `skip_if`. The survey runs
the draws in source order through EDSL shared state.

* Skipping the branch leaves the original contact fields intact. It requires
  no verification outcome and creates no reservations.
* Reaching the check preserves earlier draws even on rejection. A missing
  or invalid outcome stops the interview. A Boolean `False` skips the panel
  body and allows the following public pages to run.
* On success, use `scenario_fields` for replacements and `conditional_columns`
  for recipient declarations within the panel. Supply trusted text under the
  generated scenario keys, preserving leading zeroes. Each conditional read
  applies only when reached. An omitted value at that read becomes empty.
  A skipped read retains the previous value, if any.

Preview with distinct incoming and returned values. Check empty-field exits,
topic order and line breaks in prompts that copy contact fields. The host
still performs the lookup and controls retakes. Session restoration, additional
credential tests and web service actions inside this pattern require review.

### Check a returned panel field before its declaration

Some surveys run an empty Authenticator, end the survey if a field is
empty and then declare that same field as a recipient column. When the
declaration is unique, `data.panel_sections[].exit_field` names the
column, branch and declaration. Supply the value in the corresponding
`scenario_fields` column from the panel provider. Only a successful
verification can supply it. A failed check, absent column or non-text
value gives the branch empty text. A missing or invalid verification flag
stops at the check. A stale incoming value cannot override either route.

Inspect `prompt_inputs` for additional trusted columns inferred from
conditional text after this exit. Supply each as a string, preserving
leading zeros. Check `prompt_fragments` against the authored prompts.
The importer supports breaks and up to two foreground colors on a line
of conditional text. Test both show and hide paths after a balanced draw.
Blank or missing values render as empty text. The study operator must
confirm the column mapping and supply the external authentication service.

### Test a change to an existing panel field

For example, if the receipt maps `site` to `qsf_panel_site`, a respondent can
start at one site and authenticate at another. Use the keys in your own
receipt when assembling the ScenarioList.

```python
from edsl import Scenario, ScenarioList

rows = ScenarioList([
    Scenario({"site": "A", "qsf_panel_verified": True, "qsf_panel_site": "B"}),
    Scenario({"site": "A", "qsf_panel_verified": False}),
])
```

Test both rows and inspect the answers named by `previous_fields` and
`fields`. Compare the pages reached with the nesting in the
[Qualtrics Authenticator guide](https://www.qualtrics.com/support/survey-platform/survey-module/survey-flow/advanced-elements/authenticator/authenticator-overview/).
An empty panel can update earlier contact values without hiding later pages.
Keep the Authenticator finding open until the deployment supplies verified rows.

### Ask for a missing recipient value

A contact record may already contain a site code. If the field is empty,
the survey can ask for the code in a single text box, then copy the answer
into the same field. Look for `recipient_scenario_input` and
`conditional_piped_write` in the import report's `assignments`.

A root branch containing only embedded data can also read a recipient
column. Look for `conditional_recipient_input`. Supply each field by its
exact name in the attached ScenarioList. When the branch runs, a missing
or null value reads as empty text. When it is bypassed, the previous value
survives. The importer checks for one recipient declaration per field and
known literal writers in ordered branches. A later radio question can
display these values while recording stable choice IDs. Inspect
`GradingData` separately before using a source score.
The latter's `condition_question` records entry into the branch.
Use the question named in its `fields` mapping to check the final value.

Reopen the survey and try a scenario with `site` set to `"001"` and one
without `site`. The first should bypass the prompt and retain all three
digits. The second should ask once and use the typed code for subsequent
routing and piping. Review any additional writers, validation or conditions
on the prompt separately.

### Display conditions that read embedded fields

Check `data.distinct_spellings` for separate display tests using names
like `Arm` and `arm`. When only `Arm` is assigned by literal writes,
an undeclared `arm` used for positive comparisons with nonempty values
reads the exact scenario column. Without that column the test fails.
The report flags this distinction. Verify both spellings before supplying
a value.

The same report covers branch tests on names with leading or trailing
spaces. For example, a draw assigns `"group"`. A branch tests
`"group" == "2"` or `"group " == "3"`. With no separate `"group "`
scenario column, only draw 2 passes. Trimming the name would also admit
draw 3. Both names must occur in positive equality tests against nonempty
literals. The unpadded name must have literal assignments. A lone padded
operand, a competing writer or ambiguous prompt use still needs review.

If a participant's site controls a question directly, look for a
`recipient_scenario_input` assignment even when no flow branch mentions
the site. Supply the declared column in the attached ScenarioList. Rehearse
a matching site, a different site and a missing value. Ordinary text inputs
use empty text when missing. Check the external action report separately.
A fire-and-forget service with an explicit empty response map has no field
outputs. Importing its surrounding survey never calls the service.

Suppose only eligible participants draw a version from 1 through 2.
A Highlight (`HL/Text`) becomes a matrix with one row for each selectable
word or phrase. Every category has a color and an answer ID. Unmarked
words use a separate neutral column. `ChoiceRange` counts marked spans,
including an open upper limit when `MaxChoices` is null. The model sees
the passage and each occurrence. Coopr presents the passage with colored
controls through `text_highlight`. Review the `text_highlight` map on each
question for source IDs. Text offsets must match the original UTF-16
positions. Automatic stop words, excluded words, partial word lists,
custom sizing and dynamic passages still require review.

Inspect `image_calculation` records in `data.field_calculations` for distance
and ratio formulas. Each one-based `ChoiceNumericEntryValue/i/X` or `/Y`
operand identifies an ordered click on a required image. The importer
translates arithmetic, literal squares and square roots to `QuestionCompute`.
A missing point, negative square root input or zero divisor produces a blank
which fails ordered comparisons. Optional click slots need review.

For a direct retry branch the operand names refer to that visit. Match
`branch_flow_id` and `skip_if` to the saved routing rules. When two branches
write the same measurement, the last reached branch controls the next test.
An unanswered confirmation on that visit cannot reuse an earlier selection.

On an image Heat Map the repeated `X,Y` slots hold successive clicks.
A simple All or None order on identical slots leaves the picture, regions
and click sequence unchanged. The importer keeps subset instructions,
named slots and custom orders under review.

For `TextPosition=inline`, the prompt and the clickable image share a line
when space permits. Scoped Humanize CSS wraps the whole image below the
prompt on smaller screens. Inspect `data.inline_maps` and
`data.archived_inline_maps` and check the same point at both widths.
Use the image dimensions from the export for coordinates and polygons.

Check `data.inactive_branch_sources` for `deleted_choice_locator`.
Sometimes the question IDs in a selection test agree with each other
but refer to an absent definition, while the locator points to a choice
found only in the trash. Neither can supply an answer. In a complete,
script-free export the positive test is false. The report keeps both IDs
and the choice ID. Other tests in an Or branch can still activate it.
Review any missing consent step before deployment. A live ID, a default
selection, missing block content or an ambiguous locator still needs review.

A Heat Map can require all configured clicks or a hit in any or every
listed region. The importer maps a single `ClickedIn` clause with a
consistent And or Or join. In validation, a reference to a missing region
or a mixed expression needs review. In the root flow, consecutive
`ClickedIn` branches sometimes enumerate every polygon starting at zero
and continue past the end. After a unique submitted map, a test for a
surplus slot is false. Inspect the flow ID, QID and zero-based index in
`report.inactive_regions`. Gaps, isolated invalid indices and incomplete
maps still require review. For a branch or display rule, submit the image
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

An unconditional, balanced pick-one draw can set a formatted passage
in only some arms. A recipient declaration keeps the incoming scenario
value. An unset field with no incoming value displays as blank. A separate
plain-text field can include an earlier draw through `${e://Field/item}`.
Check `field_inputs` and `prompt_fields` on the allocation.

For a display message with one row of fixed pictures followed by the
assigned picture, provide every file. The importer requires explicit pixel
widths, a borderless table with zero cell padding and spacing, and one
image per cell. The Humanize grid keeps the original order and relative
widths. Check the text before and after the row on both branches. A
missing picture or a cell with extra content still needs review.

Consecutive branches can balance image or formatted text assignments
separately within groups. The branches must partition all known values
of one previously assigned field. Each must contain one balanced pick-one
draw with matching field sets and compatible prompt layouts. Inspect
`stratum_field` and `stratum_values` on each allocation. The shared
`prompt_index` adds that allocation's `prompt_offset` to its local code.
Verify that only the reached counter advances and that every prompt uses
the same image. For a construction example, run
`ep skills show edsl-shared-state --reference references/stratified-images.md`.

For a branch containing a declaration of independent integer draws,
inspect each `random_integer` assignment's `skip_if`, `draw` and `question`.
The same branch gate controls the random number and its conversion to an
integer. Test both versions and the path that skips the branch. Verify
that a refresh keeps the version and that a skipped participant sees
neither follow-up. Readers outside that branch still require review.

### Form entries as grid labels

Submit the form before showing the grid. For a checkbox matrix, the
importer binds a column when its heading is the exact field reference
and its display condition checks that same field for a nonempty answer.
Keep at least two fixed columns available when every field is blank.
The report lists all possible `matrix_column_keys`. Answers contain
keys such as `column_3` even when two visible headings say “Lee”.
Unsupported or ambiguous conditions remain in review.

A later single-answer grid may use the same text fields as rows.
A follow-up can test a specific cell of the earlier grid and show only
the rows that qualify. Ordinary display logic submits the source page.
A hidden or unanswered cell satisfies neither Selected nor NotSelected.
Recheck the source guard and the field after backtracking.

### Exclusive options in checkbox grids

For a multiple-answer Likert matrix the importer reads `ExclusiveAnswer`
from each answer column. The EDSL `QuestionCheckboxMatrix` stores
`exclusive_options` by label. In the CLI, check `data.exclusive_matrix_options`
after `ep surveys import-qsf`. In Coopr, selecting an exclusive column
clears other checks on that row. Choosing a regular column clears the
exclusive answer. Confirm that selections in other rows stay put.

### Carry submitted text into matrix rows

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

With archived questions enabled, a deleted grid can be reopened with
its source as a separate survey in `archived_questions.carry_forward_blocks`.
This also works for grids filtered by an earlier matrix column. The
deleted follow-up stays out of the live questionnaire.

### Carry rows from a matrix column

For a required single-answer Likert matrix, a later grid or horizontal
slider in the same fixed sequence can use `SelectedChoicesForAnswer` or
`UnselectedChoicesForAnswer`. The importer matches the original scale ID
against the submitted cell for each source row. The source can shuffle
rows and the whole block can travel in a draw. The follow-up uses the
source's authored row order. Its page starts after submission even when
the block has no explicit page break.

The CLI and sidecar list these mappings under `carried_matrix_rows`.
For each `qid`, check `source_id`, `answer_id`, `selected`, and `rows`.
A grid maps each source row ID to a stable item key. A slider maps it to
a numerical question name. An empty result skips the follow-up.
For grids and sliders, optional source rows, unknown scale IDs, mixed
fixed and carried rows and independently randomized follow-ups require review.

### Rank the selected rows and reuse the winner

A full ranking can draw from a submitted Likert column. In
`carried_matrix_rows`, each row ID maps to a rank column such as `x8`.
The order comes from the source choice order unless the ranking has its
own shuffle. With a partial source, only positive selections carry forward.
A blank cell cannot establish a negative selection. The follow-up skips
an empty bank and respects an additional display condition, such as a
count greater than one. For an archived pair the two questions live in
`archived_questions.carry_forward_blocks`. An explicit locator can connect
two unused standard blocks without adding a placement to the live flow.

For a later full ranking with fixed alternatives, the importer also
recognizes a sole matching matrix row or the first-ranked choice among
multiple matches. A choice condition can exclude a designated row.
The CLI lists these later rankings in `data.piped_rankings`. For export,
call `report.rankings[name].bind(answers)` with a mapping from EDSL names
to the earlier answers. Call `encode` or `decode` on the result to preserve
the original column IDs and blank cells. The earlier answers distinguish
two source columns that can display the same label on different paths.

Check the respondent experience before publishing. Humanize presents a
ranking control for a consecutive numeric rank question. The import keeps
the ordered answer, while the source can require typing numbers. Ambiguous
sources, mixed eligibility rules outside these patterns and duplicate
simultaneously visible labels still require review.

### Check answers collected by a panel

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

### Response-quality branches

Some Qualtrics surveys screen respondents using signals produced by the
collection platform. A single visible root Recipient declaration and a
supported comparison map to a background compute question and a branch.
For an exact reserved name without any writer, the corresponding survey
option must explicitly enable the provider. Inspect `response_quality_options`
for these bindings. The options are `BallotBoxStuffingPrevention`,
`RecaptchaV3` and `RelevantID`. A disabled option cannot supply an
undeclared field. An explicit Recipient still requires a provider.

A score declared as String must have only ordered numeric tests. A reference
to a declared score may end in one left-to-right mark (U+200E) when no
field uses the marked spelling. Other field names keep their original spelling.
The `response_quality_input` assignment maps source fields to answer names.
The import keeps a `ResponseQuality` review finding. Deploy only with a
provider that supplies the original signals for the person opening the survey.

| Provider field | Scenario value | Supported branch |
| --- | --- | --- |
| `Q_BallotBoxStuffing`, `Q_RelevantIDDuplicate` | Boolean | EqualTo or NotEqualTo with True, False, 1 or 0 |
| `Q_RecaptchaScore` | Number from 0 through 1 | Numeric equality and ordered comparisons |
| `Q_RelevantIDDuplicateScore`, `Q_RelevantIDFraudScore` | Finite nonnegative number | Numeric equality and ordered comparisons |

The CLI summary and sidecar list required keys under `response_quality_fields`.
Humanize stores them under `survey.response_quality_fields`. Coopr asks the
server provider before opening a new attempt and pins those values on resume.
Configure the provider separately. Turnstile cannot reconstruct these scores.
When running locally, attach the required keys to each scenario. The generated
questions store flags as 0 or 1. An invalid or missing input records -1 and
stops the local run at that question. Never interpret that as a source screen-out.
A colliding field name, a later rewrite, a private field or an unsupported
operator leaves the branch under review.

### Answer-based strata in conditional branches

The same `--allocation-scope` option supports balanced randomizers inside
translated QSF branches. For example, a gender question followed by separate
Woman, Man, and Nonbinary branches can give each category its own balanced
Control/Treatment randomizer. A nested age branch can further split each gender
category. Questions providing the branch inputs must precede allocation.

Each randomizer retains its own ledger. The allocation question and its state
write/read are skipped when the enclosing branch is false; all treatment
questions in that branch are skipped too. This remains true when the allocation
answer is absent. The report's `eligibility` expression records the combined
branch condition. There is no additional `block_on` setting: the source branch
structure defines the strata, including which categories exist and how missing
or declined answers are handled. Unmatched respondents receive no allocation
unless the author supplied another matching branch. Overlapping branches retain
their original behavior and may allocate in more than one randomizer.

This uses the importer's existing predicate coverage: simple selected/not-selected
question-choice tests and supported embedded-field tests, including nested
branches. Unsupported Boolean expressions or unresolved inputs still generate
review findings; their randomizers are not installed as unconditional allocators.
It does not infer a marginal-balancing policy across characteristics.

Retry identity is per randomizer. An unchanged blocking answer reuses the same
allocation. If a later interview changes an answer and reaches a different
randomizer, that randomizer has a separate ledger and may allocate the respondent
there too; this import does not freeze a global respondent profile. Preserve the
original blocking answers when resuming a study that requires immutable strata.

## Choice sampling and routed question order

The importer maps simple `All` and `SubSet` layouts on static single-answer
choice questions. In the movie/vacuum study the local model runner shows all 30
options for QID4 and QID6 and draws three from 30 for QID5 and QID7. Results
retain the displayed labels. Each label maps to its choice ID and recode in the
normalized source. The enclosing balanced flow still needs review.
[Source QSF](https://osf.io/rjefs/) · [Randomization inventory](https://github.com/expectedparrot/edsl/issues/2845)

Native EDSL also supports routing before and after a permuted block of independent
questions. Imported randomization is checked against those routing constraints.
[PreventCure design and validation cases](https://github.com/expectedparrot/edsl/issues/2823)

## A limitation resolved in the converter

Exact top-three and top-five ranks already work in `QuestionRank`. The importer reads equal consecutive-choice bounds, applies simple all-choice shuffling per interview, and maps the ordered labels to source IDs. Unequal or missing bounds need review. For source CSVs, associate the columns with the original choice IDs before calling `report.rankings[name].decode(cells)`; specify `blank="NA"` for an export that uses that sentinel.

For the expert-preferences item QID7, all 213 answered vectors and seven blank vectors decoded and re-encoded to the original columns. A saved and reopened question excerpt also mapped codes 0, 1 and 2 to the first three displayed labels in a shuffled local test-model interview. In the punishment study, QID348 round-tripped 884 top-five vectors and five blank vectors. These checks cover the ranking items and response columns. Their parent surveys still have import diagnostics. [Expert QSF](https://osf.io/rb536/) · [Expert CSV](https://osf.io/s3qrk/) · [Punishment QSF](https://osf.io/pqzch/) · [Punishment CSV](https://osf.io/65asv/files/osfstorage/6841d829877b25891685b582)

### Fixed embedded fields at survey entry

A leading Qualtrics EmbeddedData element can give every respondent the same
literal fields. The importer preserves those as text in a one-row ScenarioList
with `scenario_list_method="single_scenario"`. Attach it with
`report.survey.by(report.scenario_list)` for a model job. Pass the list and its
method to Humanize for a human survey. If an eligible balanced draw immediately
follows the declarations, each treatment row includes the fixed fields and the
list uses the balanced method. Question text and translated branches can read
these values. Recipient inputs, computed expressions, typed numeric fields and
fields written again later require separate handling.

### Balanced embedded-data rows later in the flow

An eligible uniform pick-one at entry produces a ScenarioList with method
`randomize`. Coopr samples a complete row with replacement for each participant.
Each alternative can be an Embedded Data element or a plain Qualtrics group
containing several independent literal assignments to distinct fields.
Each group remains one alternative in a pick-one draw or full permutation.
A group containing other steps, conditions, repeated writes or dependencies
between its assignments requires separate handling.
An unconditional group containing one such write, including a one-of-one draw,
sets ordinary defaults at its position in the flow.

For a later uniform pick-one, EDSL draws when the flow reaches the randomizer
and keeps the selected row’s string and nominal values (including `01`) as
text. An ineligible respondent receives empty fields.

A plain Group of field declarations and draws within a Branch executes
in order under its parent condition. A one-of-one randomizer inside the
group runs its only child. A full shuffle of complete rows may overwrite
an earlier draw. When skipped it retains the last value, recorded in
`fallback_fields`. The original group IDs remain in the parsed source.

When a balanced draw reads a field whose only custom declaration lies
in a later branch, inspect `pre_branch_scenario_input` for the exact
incoming column and the later write ID. A missing input reads as blank.
An unmatched or ambiguous name still needs review. The incoming text
does not supply a finite set of values for later routing.

A later draw can read a field set earlier. For example, a row that assigns
`message` the value `Welcome to ${e://Field/city}` uses the participant’s
previously assigned city. This works for uniform and balanced pick-one draws
and full shuffles of field writes. A shuffle uses the last write for each
field in the drawn order. The report keeps the original strings and records
the native questions in `field_inputs`. In a full permutation, `write_order`
records group IDs for grouped writes. A later unconditional full permutation
creates new answers for the fields it writes. Earlier prompts keep their
original bindings, and untouched fields retain their earlier values.

A branch may shuffle complete rows while another branch assigns a fixed
value to the same field, including a dotted label such as `item.rate`.
The importer uses the saved order for the shuffle and forwards the prior
value when a later assignment is skipped. Inspect `shuffled_field_writes`
and `conditional_literal_write` together. Test the last row of the drawn
order and the alternate fixed value.

The importer requires an earlier
assignment with a known domain and checks up to 256 input combinations per
value. References to fields written by the same draw, unavailable inputs
and mixed markup remain under review.

In a pick-one draw, a Recipient declaration without a value keeps the incoming
scenario value when another alternative assigns that field. If no value is
supplied, that alternative leaves the field blank.

### Drawing each topic once across shuffled rounds

A full shuffle can contain one pick-one draw per topic. Before the shuffle,
initialize one field per topic. Each round offers the same topics, tests the
topic's field against its initial value, displays its blocks and sets that
field to a different value. Each topic must have the same final value across
rounds. The topic order within each draw can differ. Blocks inside a round
may shuffle, but they cannot read or change those flags independently.

Use `allocation_scope` and a persistent shared-state backend. The importer
uses native block order for the rounds and a single allocator with a separate
counter per round and topic. Balanced draws choose a least-used remaining
topic. Uniform draws choose among all remaining topics. Reservations happen
when the draw is reached. Returning to the same round retrieves the existing
assignment. The import report maps each `distinct_round` assignment to its
source branches, flag fields and selected questions.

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

A survey can also shuffle several independent pools. Suppose two rounds
draw papers from a set of nine and two other rounds draw from a set of
eight. Each branch checks that a paper's field is not equal to `Seen`,
shows its block and writes `Seen` to that field. No earlier assignment
initializes these fields, so the importer starts each one blank. Each
distinct pool gets its own allocator. The first round reached in that pool
reserves a paper, which the other round in the pool must skip. The order
of branches in the source can differ between rounds.

Inspect `round_completion` for the native question names of the resulting
fields. Unselected papers retain a blank value. The importer requires
identical or disjoint topic sets, enough topics for the number of rounds,
and a consistent marker per topic. Partly overlapping sets, other writers,
early exits in an arm and blocks that read a flag during the shuffle require
review.

### Balanced embedded data

An eligible initial balanced draw produces an attached ScenarioList. When a later
unconditional root randomizer selects one balanced row of literal embedded
fields, an explicit `allocation_scope` enables the shared-state allocator at
that point in the survey. Each draw has its own ledger. Someone who exits
before a draw consumes no row. Returning to it with the same respondent ID
recovers the same alternative.

The assignment report records the selected alternative's source flow ID,
field values and native compute question names. The native fields preserve text
such as `01` and can drive subsequent branch conditions and question text.
A top-level literal assignment can supply a default before a pick-one draw.
For example, set `code` to `00` before the screening question. An eligible
respondent can receive `01` or `02`. A respondent who skips the draw keeps
`00`. The import report gives the original and updated values separate
compute questions. A later declaration cannot supply an earlier default.

Several ordered pick-one draws may write the same fields, including draws
inside branches. For example, an initial draw can give one group a fixed
condition and leave the condition blank for a second group. A later balanced
draw can assign the second group to one of two conditions. Only respondents
who reach that draw consume an allocation. A skipped draw or an alternative
that omits a field preserves its latest value. Each version has its own
compute question, so earlier prompts retain their original values.

This mapping requires ordinary literal rows and a known order for all writers
of the shared field. An opaque service, another unsupported writer or an
unresolved gate prevents the importer from assuming that a prior value survived.
Human respondents require a Coopr deployment supporting state steps on
background pages. [Coopr #4814](https://github.com/expectedparrot/coopr/pull/4814)


A recognized unconditional `EndSurvey` directly in the ordered root
terminates the executable flow. The importer retains the stop marker in
`report.flow_endings`, lists subsequent root IDs in `report.after_end_flow_ids`,
and keeps the complete source in `report.source.flow`. Later randomizers
cannot reserve slots or overwrite earlier assignments. Questions placed
only after that stop are eligible for the archive. A conditional ending,
unrecognized ending settings, quota logic or ambiguous root IDs prevent
this shortcut.

With `include_archived_questions=True`, `report.archived_questions.timed_blocks`
maps each supported unused source block ID to a standalone survey and its
Humanize schema. A timer here measures the original block page if the block is
fielded separately. The CLI includes the block surveys, settings and source
page crosswalks under `archived_questions.timed_blocks` in the JSON report.

A shuffled block can ask whether a static choice in a different unused
block was displayed or selected. The export gives no order for those
blocks. When the timer record has `choice_history`, the supplied scenario
represents a first visit with no earlier selections or displays. To reuse
the block later, pass the actual history at entry. For example, suppose
the respondent chose options 1 and 3 on QID5 and left QID8 blank.

```python
from edsl.interop.qsf import with_choice_history

package = report.archived_questions.timed_blocks[block_id]
visit = with_choice_history(
    package, displayed={"QID5", "QID8"}, selected={"QID5": ["1", "3"]}
)
```

Keep `visit.survey`, `visit.humanize_schema` and `visit.scenario_list`
together. The helper returns a fresh scenario and keeps the original
images. Include every displayed question, even if unanswered. Omit
questions skipped by routing. Supply original choice IDs as strings.
The importer checks each external menu for a unique unused placement
and static choices. Local dependencies and filtered menus need review.
The live survey keeps its own flow and timers.

When the only placement is in Trash, look in `archived_questions.timer_templates`.
A definition with no placement goes into `unplaced_timer_templates` only
when the export accounts for the blocks that can supply answers. These
maps use original QIDs. Neither map supplies a page to the live survey.
Conflicting placements and unsupported conditions still require review.

For a live retry page, open the timer whenever at least one retry
appears. EDSL can check that the timer condition is the union of the
item conditions. If one item needs two consecutive misses, keep that
pair together. Test no misses, each single miss and all misses.

For a restored quiz timer, look for `display_condition.any_of`. Each
inner list contains tests that must all hold. Any matching list enables
the timed page. Pass `controller` as a dictionary mapping the original
QIDs to required `QuestionMultipleChoice` objects with matching labels.
A test with `requires` is a retry. It appears only when the named
earlier test holds. Try a correct first answer, a successful retry and
two misses. Confirm the original timer metrics retain their source IDs.
A hidden page timer has no options for the respondent to shuffle.

For an unconditional template, call `bind_timer_to_group(template, group_name)`
from `edsl.interop.qsf` and add the result to Humanize `survey.page_timers`
with group presentation. For a template with `display_condition`, use
`restore_timer_page(template, prompts, group="reading", controller=prior)`
to build a **separate** survey and schema. For a single static choice
test, pass the original multiple-choice question with matching labels.
For an embedded field equality or inequality, omit `controller` and
supply the original field as text in the scenario. The rule applies to
every replacement prompt. Rehearse both outcomes before fielding.
Run `ep skills show edsl-human-survey --reference references/archived-timers.md`
for a worked example.

A balanced draw of literal embedded-data rows inside a translated branch runs
when an eligible respondent reaches it. Only those respondents count toward the
draw. The selected tuple stays together, including numeric-looking text. When
the branch is skipped, the fields have blank values for subsequent piping,
equality and emptiness tests. Each field must have a single source of values.

### Display submitted budgets in a table

An optional multiple-choice stem with an explicit empty option bank can
contain a comparison table. The importer turns a rectangular header and
data rows into a Markdown `SurveyMessage` when every numeric pipe occupies
a whole cell and resolves to a fixed-order budget. The active
`QuestionText` supplies the displayed labels and source IDs. Check any
editor draft warning before reuse. Humanize scopes the supported font,
alignment and color rules to this message. Coopr supplies the grid and
horizontal scrolling. Merged cells, unknown styles, required responses
and unbound sources need review.

Check `data.budget_recaps` in the CLI output. Each record maps the
one-based body row and column to a QSF source and choice, the EDSL
question and option, and the zero-based model vector index. For example,
a second option displayed in the first row still reads index one.

An archived copy has no previous submissions. Inspect
`data.archived_budget_recaps` and supply a scenario field for each
source QID, for example `{"QID12": {"schools": 60, "parks": 40}}`.
Only unambiguous budget definitions in the live survey supply these
bindings. The archive never reads the respondent's live answers.

### Constant-sum sliders

For a horizontal fixed-total slider with whole units and a zero-to-total
range, `questions[].budget_sliders` maps each source choice ID to a
budget option and starting amount. Multiply each custom thumb fraction
by the total and round half up to the nearest whole unit. The Humanize
`budget_slider_positions` setting leaves the allocation unanswered
until the respondent commits it. A null range switch is supported for
these sliders when the declared bounds agree with the total. Review
other slider formats and translated prompt variants before deployment.

### Constant-sum matrices

With a positive whole `ChoicesTotal`, static `Matrix/CS` grids become
one budget per row for `WTB` or one per column for `WVTB`. Each
`questions[].budget_cells` entry maps the final name to options with
their original `choice_id` and `answer_id`. Browser respondents see
the budgets together. A single-column `WVTB` with validation type
`None` gets independent numeric inputs with a running total, even if
a stale `ChoiceTotal` remains. In a single column, a trailing optional
write-in follows the numerical fields. A fixed total can use budget
write-ins or shuffle all options by stable choice ID.

For static `WTB` and `WOTB` grids with custom validation, inspect
`questions[].numeric_cells`. Each numerical answer retains the original
row and column IDs. Conjunctive presence checks and inclusive bounds on
every cell become required fields with the intersection of the enabled
range and cell limits. A repeated presence check on an earlier required
cell on the same fixed page does not require the current cell. Blank
defaults stay blank. Partial coverage, disjunctions, unknown references
and nonblank defaults need review.

### Calculations between fixed-total pages

A text-entry budget can read its required total from an earlier positive
integer field. A root embedded-data calculation can read a submitted amount
by source choice ID using \`ChoiceNumericEntryValue\`. The importer keeps
a separate \`QuestionCompute\` for each write. A single-write branch can
override a value after a numeric comparison or an empty-entry test.
See \`data.budget_calculations\` for the output names in flow order and
\`data.choice_keys\` for the original choice IDs.

Supported calculations include decimal addition, subtraction,
multiplication and half-up rounding to zero through eight places. Division
requires explicit rounding and a known positive divisor. Later labels and
simple rectangular message tables can display these values. Shuffled
inputs, ambiguous versions, unsupported formulas and incomplete predicates
need review. Check a missing payment separately from an explicit zero.

When an ordered comparison on a known numeric embedded field has an
explicit `RightOperand: ""`, the importer treats that term as false. Other
terms in the same group still apply. For instance, an independent overdue
flag in an OR group can still trigger a fee. A threshold of `"0"` remains a
numeric comparison. Check the `BlankBudgetThreshold` diagnostic and the
`blank_thresholds` entry on the corresponding calculation with the study
author before launch. A missing key or null operand still requires review.

### Constant-sum entry limits

To divide 100 units across three programs with a minimum of 1 and a
maximum of 80 per program, use `QuestionBudget` with `budget_sum=100`,
`min_value=1` and `max_value=80`. The bounds are inclusive whole numbers.
Typed amounts may be fractional. Each allocation must respect both the
individual limits and the total. A skipped optional question is empty.
Leaving one amount blank counts as zero and fails a positive minimum.

```sh
ep surveys create --question-type budget --question-name shares \
  --question-text "Allocate across the programs." \
  --option parks --option roads --option schools \
  --budget-sum 100 --min-value 1 --max-value 80 --output shares.ep
```

Reopen the survey and check both endpoints and two invalid splits that
still sum to 100.

```python
from edsl import Survey

shares = Survey.git.load("shares.ep", sync_coop=False)["shares"]
validate = shares.create_response_model()
assert validate(answer=[1, 19, 80]).answer == [1, 19, 80]
for split in ([0, 20, 80], [1, 18, 81]):
    try:
        validate(answer=split)
    except ValueError:
        continue
    raise AssertionError(split)
```

For QSF text boxes with `ChoicesTotal` and `EnforceRange` enabled,
`ep surveys import-qsf` lists limits that further restrict the total in
`data.budget_limits`. Check the source question ID, the EDSL names and
the saved range. Impossible ranges, ambiguous totals and active custom
comparisons need separate review.

An optional single-line write-in on a fixed-total budget becomes a separate
free-text answer on the same page. The CLI lists the source choice IDs in
`data.budget_row_inputs`. Humanize uses `row_text_questions` keyed by the
actual option, including the stable `choice_<id>` key on shuffled rows.
Archived write-ins stay with the archived budget. Required write-ins,
custom text constraints and ambiguous row mappings need review.
A horizontal slider with a visible value, no custom start and a range
covering the full total can also keep a write-in. The native budget
uses numeric inputs for these amounts.

A saved `Randomization.Type` of `None` leaves the author’s order intact.
If validation type is `ChoicesTotal`, a leftover `CustomValidation` object
does not replace the active total. The importer reports the saved setting
so a reviewer can compare the rule with the source. Active custom rules
require separate translation.

A text box can retain fractions from an earlier slider configuration.
These have no effect on the typed starting value. A bounded, fixed-total
text grid with an explicit spacer and complete row labels uses the required
sum as its instruction. Active defaults, missing labels or an additional
entry restriction still need review.

A fixed-total text-entry budget can label its options with answers from
earlier pages, including fields of a text-entry form. Each label renders
literally. Each amount stays tied to `choice_<id>` in the order shown. Inspect
`data.choice_keys` for the crosswalk and `data.labelled_budgets` for the
question names. Unsupported references, dynamic choice sets and subsets
still require review. Rehearse repeated and empty names with
`ep skills show edsl-surveys --reference references/budget-labels.md`.

A full `Randomization.Type=All` shuffle on a fixed-total text entry uses
`questions_to_randomize`. Every row has an answer key based on its choice
ID. A saved numeric axis running from zero through the total on these text
boxes does not impose an extra step constraint. Check the shuffled keys
with `ep skills show edsl-surveys --reference references/shuffled-budgets.md`.

### Text boxes on Likert rows

For a table with single-answer, dropdown or multiple-answer rows, a row
with `TextEntry` gets a named free-text answer on the matrix page.
The report and `ep surveys import-qsf` output (`matrix_row_inputs`) map
each source row ID to that answer. Humanize uses `row_text_questions`
to place the control by its row key. A submitted `ChoiceTextEntryValue/8`
can supply text to later prompts or a branch such as `DoesNotContain`.
A missing text answer behaves like an empty string in that comparison.

In a later single-answer Likert grid, a row can repeat the submitted
write-in as its label. Its `Empty` or `NotEmpty` condition reads the named
free-text answer. A separate `Selected` condition reads the original
matrix cell, even when that matrix has checkboxes or shuffled rows.
Check `item_labels` against the destination keys such as `row_31`. Clear
the text while keeping the cell selected and verify that only the rows
depending on that text change. Same-page, hidden and unbound source
fields still require review.

For rows shown by an earlier selection, verify both the grid keys and
their text questions after changing that answer. A conditional row's
write-in cannot yet control a later branch. Inputs with separate validation,
ambiguous row identities and unsupported question draws require review.
A sequential interview uses the same named answers as separate questions.

### Recall a submitted ranking or matrix answer

For a full static ranking, `ChoiceGroup/ChoiceWithLowestValue` shows the
label at position one. For a single-answer Likert matrix,
`ChoiceGroup/SelectedAnswers/4` shows the answer for source row 4 and
`SelectedAnswerRecode/4` uses its explicit column code. Unknown IDs,
missing codes and same-page references stay under review. Follow-up
row captions can repeat ratings while fixed keys preserve the row identity.
A grid with the same selected column in every row uses Humanize
`preselection`. Mixed or partial defaults need review.

In passive text messages the importer removes plain text explicitly hidden
by inline `display:none` before resolving answer references. The source
retains the original HTML. Ambiguous visibility, such as a competing
display rule or nested media, requires review. This does not run scripts
or implement arbitrary page CSS.

### Piped matrix rows after a shuffle

A completed question shuffle can supply earlier answers to a later block, including individual fields of a shuffled form. Reorder the source forms and check that each reference still uses the same source question and field ID. Keep references between members of the same shuffle under review.

For a single-answer Likert matrix whose piped rows could render with identical text, inspect `ep surveys show`. When `item_labels` is present, a key such as `row_8` corresponds to source choice ID 8. Check the label in both the original and shuffled order. Try entering the same value twice and verify that two different ratings survive a save and reload. For a row that depends on nonempty submitted text, inspect the `question_items` template and the skip rule for an empty grid. Unsupported row conditions produce a `DisplayLogic` finding. References to unresolved sources still need review.

### Balanced treatment groups with embedded fields and pages

When each arm starts by setting a literal row and then presents a sequence of
blocks, the selected row and those pages come from the same assignment. At survey
entry, the attached balanced ScenarioList includes an arm index so even two rows
with the same authored values can route to different pages. Later in the flow,
the existing shared-state allocator runs at the draw. A skipped branch leaves
the fields blank and consumes no allocation. The assignment report records
each arm's embedded-data flow ID, its values and its block and question names.

An unconditional timer can share a page with condition-specific prompts when the
imported assignment guarantees at least one visible prompt for every field value.
This includes an attached ScenarioList and unconditional in-flow draws. A field
set only on some branches cannot establish that guarantee.

### Randomized embedded-field write order

When a randomizer runs every child and the children write literal embedded
data, the importer records the shuffled source Flow IDs in a text answer such
as `FL_24_DO`. Each field takes its value from the last child that wrote it.
The assignment report maps the order and the resulting fields to their native
question names. A skipped randomizer has no recorded order.

At entry, when every child sets the same attachable fields, each ScenarioList
row identifies a possible last writer and its values. Sample with
`scenario_list_method="randomize"`. Every child runs once per visit, so even
presentation gives each child one presentation regardless of which finishes
last. The survey shuffles the remaining children without replacement.
For a later randomizer the order is drawn where it occurs in the flow.

When checking whether question JavaScript can change an embedded field, the
importer follows the source flow into every branch and randomizer arm. A script
confined to Trash or an unused block remains available for review in the archive.
Comments and the editor's empty load, ready, and unload callbacks have no effect
on field values. The original QSF retains their text.

For a balanced one-of-N flow draw with per-arm branch conditions, the
importer evaluates the conditions at the draw and passes the eligible arm
IDs to EDSL's shared-state allocator. Submit `allocation_scope` when
importing this draw. A respondent with no eligible arms continues without a
reservation. On a selected route, leading embedded-data assignments take
effect before the block and trailing assignments take effect after its pages.
The report identifies the computed eligible list in `eligible_question`
when eligibility differs by arm. Unsupported predicates remain review findings.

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

### Branch on a submitted timer

A `NotEmpty` condition on Page Submit or Click Count can identify a completed
timed page. Check `data.timer_presence` for the metric names and the routing
field. Coopr records both measurements on submission when both are enabled,
including zero clicks. The importer checks for a numeric Page Submit value.
It requires a unique prior visit and both metrics for the click count test.
First and last clicks can be absent even on a submitted page.

For a timed card sort with a truncated description, inspect
`data.group_rank_drafts` and the saved `group_ranks[name].alternate_prompt`.
When the generated description uniquely matches the current prompt and
the prompt illustrates the same images as the cards, an older caption
with a disjoint set of images can remain as an inactive draft. The importer
checks the draft markup without fetching its images. Compare both versions
before publishing. Test each arm and check that a skipped timer supplies
no routing value.

### Browser metadata

For a Qualtrics Meta Info item, inspect `report.browser_metadata` for the source
QID, flow placement, page number, metric choice IDs and export names. Supply
`report.humanize_schema` when publishing the survey to Coopr. A browser
submitting that page records the declared fields. The response table uses
columns such as `browser_metadata.MetaInfo_Resolution`. An unvisited or
unsubmitted page has empty cells. Questions answered by a model produce no
browser sample.

The [Qualtrics schema](https://developer-docs.qualtrics.com/docs/public-api/surveyDefinitions/schemas/get-survey-version-response/)
describes `ChoiceOrder` as the display order. For a hidden Meta item with
all seven standard text inputs, the importer uses the declared fields
even if the order lists only some of them. This is an inference. Inspect
`source_choice_order` and `fields_outside_order`, especially `user_agent`.
Confirm these columns with the researcher before collecting any data.
Unknown IDs, repeats, disabled inputs and incomplete sets with partial
orders require review.

Device rules on individual questions and flow branches share the
attempt-opening observation named by `report.device_types_field`. Coopr can
use this observation to skip a page before collecting any page metadata.
A missing observation satisfies neither a positive nor a negative test.

When every prompt can be hidden, look for `skip_if_empty` on the capture
record. Coopr records a sample only on submission of the visible group.
Test the skipped route and check for empty export cells, including the
user agent. Leave the field list as declared by the source.

A live follow-up shares the decision page. The browser samples that group
whether or not the respondent reveals the follow-up. An ordinary follow-up
that reads a submitted answer starts a new page. When the Meta item comes
before that boundary, the capture stays on the decision page and
`submitted_before` identifies the first follow-up QID. The original
`source_page` number is unchanged. Never move the capture back from a
later page. A Meta item alone on its page becomes an inactive template.
Unresolved display conditions and repeated placements or export tags
require review. With `include_archived_questions=True`, eligible
Trash items appear under `archived_questions.metadata_templates`. To restore
one, use `bind_metadata_to_page(template, page_name)` and add the result to the
destination survey's `survey.browser_metadata` list. The page name must match
the presentation mode (question or group).

For a single-answer multiple choice question with only `{~SubSet~}` slots,
the importer checks that the eligible and hidden choices partition the source
IDs. A uniform draw uses `option_sample_size` on the eligible options. With
`EvenPresentation` and a smaller draw, supply `allocation_scope` and a stable
`respondent_id`. A shared allocator selects source IDs when the page is
entered. The options render from that saved assignment, including on retry.
Subsequent branches still use the original choice identities. Allocation
counts page entry even if a respondent leaves without submitting an answer.
Balanced draws on conditional questions, mixed slots, dynamic options and
write-ins require review.

For a static single-answer Likert or bipolar matrix, a simple `Randomization.Type = All`
sets `QuestionMatrix.randomize_items`. The respondent's statements shuffle,
the answer scale stays in its authored order, and answers are keyed by
statement. Bipolar matrices use the pair as the saved row key. Humanize
displays the first and last cell labels at opposite ends of the row.
Check `data.bipolar_matrices` in the CLI for the source IDs, EDSL names
and archive status. The left label goes with the first answer in
`AnswerOrder`, even if its ID is numerically larger. An escaped colon
belongs to the text. With a left title, an empty right side and two
explicit scale headers on a longer scale, the title stays above the row
and the two headers supply the endpoints. A single authored heading
appears with the prompt. Ambiguous pairs retain their original row text
for review. When both endpoints include text from a prior free-text
answer via `${q\://QID9/ChoiceTextEntryValue}`, the row key is
`row_<choice ID>`. The endpoints render the submitted text literally,
including any colons or template delimiters.
A per-statement display condition, dynamic choices or an
additional scale randomization requires review. An explicit `Type = None` with empty
advanced and subset settings preserves the authored order.

For multiple choice and matrix questions, the QSF can retain
`ConsistentScaleReversal` after the author changes the order mode.
[Qualtrics documents the setting](https://www.qualtrics.com/support/survey-platform/survey-module/question-options/choice-randomization/)
as a way to coordinate reversals. With a plain `All` or `None` mode,
the importer uses that mode. For an advanced layout it requires an explicitly
empty reversal pool before ignoring the switch. Balanced subset membership
still needs an allocation scope. An active reversal stays under review.

A later prompt can display `${q://QID1/SelectedChoicesRecode}` from an
earlier submitted single-choice question. The importer joins each label to
its original choice ID and looks up the explicit decimal or integer in `RecodeValues`.
Leading zeroes and negative signs survive option shuffles. A blank source
label uses its stable `[id]` answer key. Repeated labels use keys such as
`5 [2]` and `5 [12]`, which can map to opposite scores. Missing or incomplete
code tables, key collisions, dynamic choices, write-ins and references across
unordered siblings stay under review. A skipped source renders as empty.
In a visible prompt, check literal formulas separately from direct pipes.

A validated single numeric entry with no choice bank also supports
`${q://QID1/ChoiceNumericEntryValue/1}`. A later prompt or a Likert row
can multiply a submitted number or a single-choice recode by a nonnegative
decimal constant. For example, `$$e{round(q://QID1/ChoiceTextEntryValue * 0.1,2)}`
displays a tenth of a price with a dollar sign. The first dollar sign is
literal. The second starts the calculation. Row keys remain tied to source
IDs when several offers display the same price.

For a unit conversion, `$e{round((100 - (q://QID2/SelectedChoicesRecode * 10)) / 2)}`
subtracts the product from 100, divides by 2 and rounds to the nearest
integer. Division needs a positive constant and an explicit round operation.
EDSL rounds ties away from zero, with zero to eight decimal places.
A missing value displays as blank. Verify rounding against your source
survey before launch. Other formulas remain visible for review.

For an embedded score, `$e{ 1 - (1 - q://QID1/SelectedChoicesRecode) *
(1 - q://QID2/SelectedChoicesRecode) }` can feed later numeric branches.
Each required single-choice question must appear once before the calculation
and have a known integer code for every option. A missing or unknown
answer yields a blank. Parentheses, integer constants, addition, subtraction
and multiplication are supported together. Division, mixed input types and
ambiguous codes need review. Check `data.field_calculations` in the CLI receipt.
If `RecodeValues` is absent, arithmetic may use [default recode values](https://www.qualtrics.com/support/survey-platform/survey-module/question-options/recode-values/)
only for static, unshuffled single choices with plain display entries and IDs
in exact order 1 through N. Compare `default_recodes` with the codebook before
launch, especially after edits to a survey that collected responses. A partial
or null recode map still needs review.
An independent score can succeed while another in the same flow step appears
under `unresolved_fields`. Review those fields and dependent branches.

For an isolated set of output scores, a deleted question has no answer to
read. EDSL can infer a zero operand for a binary single choice with explicit
0/1 codes, no default and placements exclusively in unused Trash. The CLI
lists each affected field and question ID in
`data.field_calculations[].deleted_recode_inputs` and emits `DeletedRecode`.
The corresponding `operands` entry is null. Verify the resulting scores with
the study owner or released data before using them.

This is an inference about arithmetic, never a synthetic answer. For example,
`1 - deleted * live` yields 1 for valid live choices and stays blank for an
unanswered live choice. A surviving live term, a missing definition, an unused
standard block, or a score that feeds respondent routing, prompts or quotas
requires review. The importer can follow a series of numeric field writes
including branches that only set other fields.

An ordinary display condition can require a submit before a follow-up even
when the block has no page break element. The follow-up can then quote the
selected label from this visit. A reactive condition on an open page leaves
the pipe under review. When the blocks shuffle, the answer and its follow-up
travel together.

Single-answer Profile matrices carry the source text for each cell in
`QuestionMatrix.cell_labels`. This dictionary maps each row label to its
cell text in column order. A column keeps its answer code even when the
displayed text differs by row. Row shuffles keep labels with the statement.
Use a Coopr build with matrix cell rendering for these surveys.

An all-random matrix can retain extra slots after statements are removed.
The importer shuffles the surviving statements only when the choice bank
and authored order agree and the pool covers each live ID exactly once.
It never infers positions for missing rows in mixed fixed and shuffled layouts.

Advanced statement order also maps to the native matrix when every row is
accounted for in the shuffle pool, a fixed slot, or the list of hidden rows. The importer uses
`items_to_pin` for the fixed statements, including fixed slots that differ
from the original choice order. Explicitly hidden rows are omitted from the response grid. A
random subset still requires review.

[Qualtrics choice randomization](https://www.qualtrics.com/support/survey-platform/survey-module/question-options/choice-randomization/)
can reverse a list as a unit. With `ConsistentScaleReversal`, supported
multiple-choice lists and matrix columns use one shared direction. A fixed
opt-out stays in place. A matrix can also have a reversible group of
statements and a separate shuffled group. Each source ID must occupy one
slot. The grid stores `items_to_reverse` and `consistent_item_reversal`.
Incomplete layouts, ambiguous IDs and conditional pools still need review.

A recipient field can take an initial value from the contact record or survey
link. When every arm of a later top-level randomizer explicitly writes this
field, subsequent pages read the selected arm's value. The compiler still
reports the external input. A draw at survey entry can use a ScenarioList.
After an intervening page, a balanced draw runs when that respondent reaches
the randomizer, and its computed fields are available to subsequent pages.
Conditional overwrites, additional writers and later recipient declarations
can still require review.


A visible `PageTimer` with a positive `Seconds` and an omitted `CountDirection` counts
down from `Seconds`. The countdown can reach zero and stay there while the
participant finishes the page. `MaxSeconds` sets the automatic deadline and
`MinSeconds` controls when manual advance becomes available. In the
[Anagrams study](https://osf.io/spkya/) the authors describe the 20-second
countdown. In the [team-task study](https://osf.io/kzrxp/) they instruct
participants to click after zero.


An unconditional page timer or browser metadata capture can accompany prompts
with complementary visibility tests. For example, one prompt can appear when
an earlier choice is selected and another when that same choice is unselected.
The importer checks the operand and the translated condition on both prompts.
A test that depends on an answer on the page still requires review.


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

A prompt marked for in-page display can use native page-entry routing when
every test reads a selected or unselected choice from an earlier, completed
page in the authored order. If the source page is conditional, the target
must share its branch guard. Inside a block that moves as a unit, a later
page can read an unconditional choice from its own visit. It can also
compare an unambiguous earlier text entry, including an `IgnoreCase` test.
An explicit page break makes this a submitted answer even if the export
says `inPage`. A condition mixing submitted and still editable answers
needs review.

For a fixed page inside a flow action that needs review, the importer can
still bind a live follow-up to an unconditional choice on that page. This
leaves the enclosing action in the diagnostics. For example, a working
live follow-up under an Authenticator requires separate access control
before deployment.

For a live follow-up on the same fixed page, Humanize can test a selected
choice or a cell in a single-answer Likert matrix. For example,
`{"source": "rating", "row": "Tea", "option": "High"}` shows the follow-up
when the respondent rates Tea as High. The importer resolves both source
IDs to labels so shuffling the rows preserves the test. An unanswered row
keeps the follow-up hidden. Coopr rechecks visibility on submission.

A side-by-side table with a single static single-answer or dropdown column
imports as a native matrix. The matrix keeps the parent prompt, column heading,
row order, answer scale, response requirement and any full row shuffle.
`report.side_by_side` and `report.archived_questions.side_by_side` map the
native question name back to the nested column QID, export tag, row and answer
IDs, labels and recodes. Dropdowns use the native single-choice grid.
Tables with independent static response columns import as one
`QuestionSideBySide`. This preserves the shared rows, column order and each
column's radio, dropdown, checkbox, text or numeric cells. Its crosswalk
under `report.side_by_side[name]["columns"]` is keyed by source column ID.
Numeric zero and text such as `"05"` retain their original types. A full
row shuffle uses `randomize_items=True` on the table. Every column follows
one row order, drawn once per interview. The source row labels and column
keys remain the answer keys. Samples, balanced row selection, custom scripts
and custom validation require review.

For a side-by-side table with images in the prompt or headings,
pass the source raster files in `graphics`. The importer keeps a
`QuestionSideBySide` even for a single column so the heading can be
displayed separately. Each distinct file occupies one scenario field.
Humanize renders `prompt_content` above the table and `column_content`
inside header cells by source column key. The native prompt includes the
same file references with their column keys. The respondent still answers
by row and column. Check the archived ScenarioList separately. Missing files,
picture headings with dynamic captions and pictures in answer options require review.

For a branch on a submitted browser header, inspect `data.user_agent_fields` in the `ep surveys import-qsf` receipt. The source must capture User Agent on an earlier visible page. In Humanize, give that capture a unique `user_agent_field` and include `user_agent` in its exported fields. Coopr uses the submitted header on resume. A missing sample satisfies neither Contains nor Does Not Contain. A header is self-reported and unsuitable for identity or access checks. Disclose collection to respondents. When simulating these paths in EDSL, provide a representative header in the named scenario field.

For a balanced page sample repeated under mutually exclusive branches, check `data.shared_page_allocators`. Each listed block uses one set of counts. Each placement has its own question names. To build this design, draw a single introduction, branch on the selected introduction and reuse the same scoped EDSL balanced allocator for each occurrence of a given sample. Use a separate allocator for each distinct sample. Reopen a response and verify that a skipped branch consumes no assignment. Fixed browser captures belong on the displayed sample page. Timers and browser captures use the same automatic page breaks as the prompts.

For example, suppose both routes sample one of two messages, A or B, then ask a different follow-up for each message. Use the assignment from the current route for `Displayed` and `NotDisplayed` on later fixed pages in that branch. A message can appear without an answer. If another page depends on the follow-up answer, require both the matching assignment and the selected answer. Test both routes and check that the skipped route shows no follow-ups.

Inspect `data.inactive_field_draws` for top-level randomizers explicitly set to select zero alternatives. The importer preserves the original draw in the source report and creates no assignment when every alternative contains only unused literal embedded data. A live field reference, unknown action or inconsistent count keeps the draw under review. To build a new survey with a disabled treatment, omit that allocation until you intend to collect it.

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

### Blank embedded-data editor rows

Some QSFs include untouched “Create New Field or Choose From Dropdown...”
rows alongside the treatment values in an allocation. The compiler ignores
these empty recipient rows when no other part of the file references the
name. The original source remains in the import report. A declared value,
custom metadata or a reference to that name keeps the field under review.
The allocation still uses the original alternatives and balance policy.

### Follow-ups in shuffled groups

A screener and its dependent branch can move together. The importer
checks the choice after the earlier block in that group. A branch that
checks another group's answer requires a separate proof because that
group may come later.

A branch in a full shuffle can also ask a multiple-choice or checkbox
screener before an inner full shuffle of conditional follow-ups. A reused
block gets a separate answer name in each treatment. For example, if a
participant chooses five of fifteen traits, all fifteen follow-ups have
a position in the inner shuffle. Only the five selected traits open their
pages. The outer draw still uses its own allocation rule. A controller
that can move after its readers, recur in the same branch or be skipped
cannot provide this guarantee.

For pictured follow-ups, supply each original raster through `graphics`.
A display or text-entry prompt can include the value of an earlier,
unconditional `literal_write` alongside an inline image. The importer
checks the single writer and the exact text before building scoped CSS
and Humanize `prompt_content`. A mutable scenario column cannot supply
a fixed caption. Check remaining `Media` diagnostics before fielding.

For an `Empty` or `NotEmpty` test on a required single slider, the
importer can compare the saved positions of two groups in a full
shuffle. Every path through the source group must visit the slider
once, including each alternative of a pick-one draw. A submitted zero
counts as a response. Optional, conditional and auto-advanced sliders
cannot supply this guarantee. Check each `block_precedence` record's
`source_block`, `target_block`, `source_qid` and `operator` against the
source export. Run `ep skills show edsl-surveys --reference references/between-blocks.md`
to rehearse both orders.

### Drawing topics by prior display

A full shuffle of pick-one draws can interleave several story pools.
Rounds drawing from identical topic groups share one allocator. Disjoint
pools have independent histories. Partially overlapping pools require
review. Each selectable branch must require that
none of its topic's introductory text questions has been displayed, and
its block must show one of those introductions unconditionally. A topic
can therefore have different story variants in different rounds. The
importer rejects ambiguous reuse outside the draw and mixed eligibility
rules. Later display tests use the saved choices of variant, including
when a source block occurs in several rounds.

Each `display_round` entry in the import report lists `unseen_questions`
and `displayed_question` per selectable alternative. A branch requiring
its own introduction to have already appeared can never run if every
placement has that same requirement and nothing else can show it. In
that case the report preserves its ID with `requires_displayed` and
`unreachable: true`. The allocator excludes it. Each pool must still
have at least two available topics and enough for all its rounds.

For a runnable example, use
`ep skills show edsl-shared-state --reference references/interleaved-rounds.md`.

When a full question shuffle
uses separated positions on one page, the native fixed slots keep the
intervening prompts and the page timer in place.

### Matrix displays and carousels

`ep surveys import-qsf` lists display-only Likert definitions in
`data.matrix_displays`. A list has a heading ending in a colon, explicitly
empty answer columns, optional validation and static bulleted rows. The
`rows` mapping identifies each message by its Qualtrics row ID. A full
shuffle uses EDSL fixed page slots and preserves the heading.

A timed picture needs explicitly empty row and column banks and orders,
a single picture prompt with a page timer and an available raster. Where
the editor retained a required response or a row shuffle, the next page
must supply the same full shuffle and all its rows in an actual grid.
Verify the `following_grid` inference against the original survey. The
image travels in the ScenarioList and the timer stays on the picture page.

For `Matrix/Likert/SACV`, `data.matrix_carousels` reports the Humanize
carousel format. `AutoadvanceStatements` sets `advance_on_select`.
Disabling `ShowProgress` hides only that question's item count. The
answer remains a matrix of statements and selected scale points.

### Restoring a deleted allocation with confirmation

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


```python
from edsl.interop.qsf import restore_total_confirmation

template = report.archived_questions.total_confirmation_templates["QID8"]
page = restore_total_confirmation(
    template,
    replacement={"q://QID5/ChoiceNumericEntryValue/3": "q://QID8/ChoiceNumericEntryValue/3"},
    slider_prompt="Allocate your spending",
    confirmation_prompt="Keep these amounts even though the total differs?",
)
```

Use the source IDs from your export. Review `page.row_questions` and
validate `page.survey` with `page.humanize_schema`. The EDSL skip rule
controls the follow-up in sequential interviews. Coopr enforces approval
on the grouped page.

### Best and worst choices

For a forced `Matrix/MaxDiff` task, the importer requires two fixed
exclusive endpoints and at least two exclusive rows. It preserves the
answer order. A full row shuffle uses `randomize_items`. The
`best_worst` assignment in `data.best_worst` pairs original choice IDs
with row keys, answer IDs with column text and choice IDs with any export
tags. For example, if `rows["8"]` is `row_8` and `columns["2"]` is
`Least`, an answer of `Least` on `row_8` means choice 8 received answer 2.
Leave unselected rows blank. Each endpoint needs exactly one distinct row.
Check the source IDs after reopening a shuffled page. Optional assignments,
dynamic cells, subsets, alternate column orders and custom validation
still require review.

### Radio rankings and quiz feedback

For static radio rankings (`RO`, `RB`, `TX`) with validation type `None`,
`QuestionMatrix(unique_columns=True)` keeps one column per rank and
one key per source choice. The `rank_grid` assignment maps each original
ID to a key such as `row_8`. The answer `{"row_8": "3"}` assigns third
place even if both earlier ranks are blank. Optional grids allow partial
submissions. Required grids need a value for every row. A full shuffle
randomizes rows while preserving the column values.

A submitted `ChoiceNumericEntryValue` test compares the rank of the
named row. An omitted row satisfies neither equality nor inequality.
A later `QuestionDisplayed` condition can use that feedback message's
visibility to decide whether to offer another attempt. Check the
`data.rank_grids` mapping and re-run both quiz paths. Custom rank domains
and dynamic row lists still require separate translation.

### Card sorting and placement rules

For Pick, Group, & Rank, shuffle only the initial card pool. Keep unique
plain values for rule evaluation and the ordered lists in the response.
Humanize stores supported formatted card and group labels in
`choice_content` and `group_content`. The report keeps choice IDs,
identity recodes, complete export names and any verified alternate wording
in `group_ranks`. Group indices begin at zero and ranks begin at one.
A submitted placement can gate a later block at any rank. In one group,
`ChoiceGroup/SelectedChoices` lists the original labels in rank order.
`SelectedChoicesTextEntry` substitutes entered details where available.
Across groups, these pipes require a maximum of one placement overall.

For required one-to-one matching, the importer accepts a conjunction of
`Selected` checks on the same question covering every choice and group once
with a one-card limit per group. It resolves source IDs and zero-based groups
before shuffling. Inspect `data.required_matches` in the CLI. A reference to a
library retry message stays in `report.group_ranks[name].validation_message`.
Coopr uses a generic retry prompt and exposes the matching key in browser data.

Check `data.ranked_write_ins` and `data.initial_groups` in CLI output
and the corresponding `archived_` fields for unused questions. Starting
placements keep their groups and ranks when the unassigned pool shuffles.
For a text-enabled card, use `groups, ranks, text = mapping.encode_with_text(answer)`
and `mapping.decode(groups, ranks, text_cells=text)`. All three dictionaries
use source choice IDs. The third contains only text-enabled cards.
Review ambiguous labels, active content, subset draws and custom validation.
Rehearse the design with
`ep skills show edsl-surveys --reference references/group-rank.md`.

For library pictures, supply each original with `--graphic IM_id@version path`
(or `IM_id` for an unversioned reference). Retain the scenario attachment.
Inspect `choice_images` by question and answer key. An uncaptioned card uses
`card_<choice ID>` and hides the label. The library title can reveal the
answer. Do not pipe image keys as selected captions. A single-group
`ChoiceNumericEntryValue/Rank/<id>` equality can test a one-based position.
An unscoped rank with multiple groups requires review. See
`ep skills show edsl-surveys --reference references/image-cards.md`.

An inline picture-only card can reference a local original supplied with
`--graphic URL FILE`. Match the exact source URL. No third-party URL is
retrieved during import. For a library URL, the ID also works. Pictures
in the instructions and in the deck share a scenario file but can use
different pixel dimensions. Cards with several images, conflicting size
rules or mixed HTML captions require review. Check the other arms too.
A preset bundle with supported pictures in the stem and every choice
binds each occurrence in order. A follow-up can use a conditional
message's visibility on the same page when that visibility is already
known from earlier submissions.

### Inclusive limits on individual form fields

A picture on a text entry form labels one answer. Supply each library file
with `--graphic IM_fruit apple.png` or a version such as `IM_fruit@2`.
Inspect `data.form_images` and `data.archived_form_images` by source choice
ID. Each row names the question and the scenario field holding its FileStore.
The grouped human page shows the heading once, then each label and image
in source order. Model prompts repeat the heading with each response field.
An empty editor slot keeps its answer under a bracketed field ID. If a
referenced file is missing, the entire form needs review.

For a text entry form with active custom validation, the importer can
translate a conjunction of literal `GreaterThanOrEqual` and
`LessThanOrEqual` tests on its own fields. It intersects repeated
bounds by source choice ID and preserves zero as a real endpoint.
Inspect `data.form_bounds` for the answer names and inclusive limits.
A null endpoint means that side is open. Fields without comparisons
keep their free text input. Later prompts can use the original numeric
spelling submitted by a human respondent.

The source response setting controls whether a field may be skipped.
Check blank submissions and reminders in the human preview. The range
checks use native validation messages. Compare those with any custom
message in the original. Disabled logic stays inactive. If the rule
mixes AND and OR, refers to another question, uses a computed limit or
has conflicting bounds, review the entire rule before fielding.
No total or integer step is inferred from the prompt.

### Read a submitted table cell or recover a form reference

In a side-by-side table, `${q://QID8%232/ChoiceTextEntryValue/4/1}`
reads text field 1 of column 2 in row 4. The importer checks the column's
own ID, `QID8#2`, and looks up the EDSL row key in `report.side_by_side`.
Piping into a later prompt or an individual slider or form row uses
`table_entry` and `verbatim`. A skipped cell contributes blank text.
Numbers, unknown fields and same-page reads remain unresolved.

An invalid form reference in a repeated multiple-choice prompt can
sometimes be recovered. The importer needs one malformed source token,
a different valid reference to the same submitted form, at least two
options using the correct field, and at least two matching prompts with
the same option references in the block. A missing QID, an existing
source or a disagreement about the field stays unresolved. Recovery
changes only the translated prompt. Inspect `RecoveredFormReference`
and `data.recovered_form_references` before deploying. The original,
replacement, submitted question name and matching question IDs allow
a reviewer to check this inference against the QSF.

### Text answers in repeated conversations

A later prompt can quote a free-text reply from a block that appears
on several paths. EDSL requires every placement to be accounted for
and each pair of paths to be mutually exclusive. It checks the selected
answer and the saved uniform draw again when rendering. Change the
branch after answering both versions. The earlier response must stay
hidden even if the active response is empty.

A missing text ID sometimes occurs in several copies of a transcript.
Inspect `data.recovered_entry_pipes` for `kind="transcript"`. The importer
matches the entire visible history up to the missing turn, including
at least two distinct earlier text references. It requires one matching
input, two or more prompts with the missing ID and agreement among
recaps that supply an ID. At least two later pages in the input block
must confirm the same answer in that position. The original QSF stays
unchanged.

Check `referenced_id`, `local_id`, `block_id` and `witness_ids` against
the source. This reconstructs the likely intended conversation. Confirm
each inference before fielding. A valid reference to a different arm
keeps its ID, even if that makes one reply blank.

### Text answers in copied alternatives

A translated radio question can still refer to a missing text question or
one in the other arm of a two-block pick-one draw. EDSL infers an earlier
local entry only when the two page layouts agree, each saved draft names
its own entry, and both versions of the corresponding question in the other
arm confirm the same relationship. It compares visible wording around
the reference, original entry wording and translated instructions. It
reads the reference from `QuestionText_Unsafe` as evidence and keeps
the live translation. No draft HTML is inserted.

Inspect `data.recovered_entry_pipes` and the `EntryReference` diagnostic.
Compare `referenced_id` with `local_id`, then check `witness_id` and
`witness_entry` in the other block under `draw_id`. This is an inference
about the intended survey. Confirm it before fielding. Same-page entries,
missing corroboration and draws that can show both blocks stay unresolved.

### Score fields, visibility and exit destinations

A prompt can display one or more integer category totals from submitted
pages in the same fixed block. For example, `You got ${gr://SC_a/Score}
out of five` uses the original choice IDs and the saved answer labels.
The question text computes the total directly. A separate embedded field
is unnecessary. Check `PipedText` for unresolved references, including
same-page grades, repeated attempts, weighted means and formulas.

A direct category read such as `${gr://SC_a/Score}` can initialize a field
that a later branch overwrites with a literal or recalculated score. The
initial `score_field_write` and subsequent writes use distinct text compute
questions so a replacement such as `NA` remains possible. A skipped branch
keeps the last value. Earlier graded questions with translated display
conditions contribute zero when skipped. The importer requires uniquely
placed inputs, a finite set of totals and unambiguous writes. Review draws
that can reorder these writes. See `data.score_replacements` in the import
response and run `ep skills show edsl-surveys --reference references/score-snapshots.md`.

An unconditional category read followed immediately by a replacement of
the same fields can normalize each score. For example, after reading
`${gr://SC_a/Score}`, the next declaration can use
`$e{ round((${gr://SC_a/Score} - 2)/(5*2 - 2)*100, 0) }`.
The compiler checks both references, the positive range and all writers,
then builds a finite lookup. Half points round away from zero. The importer
does not clamp results for partial answers. Inspect `score_percentages`
and test both sides of each cutoff. Unknown categories, extra writers and
nonconstant bounds require review.

An ordered Embedded Data declaration can also compute a new field from
earlier numeric text entries, single-row slider totals and numeric fields,
including previously assigned treatment values. For example,
`$e{round((q://QID1/TotalSum - 5) * e://Field/weight, 0)}` becomes a
`QuestionCompute` at that point in the flow. Inspect `data.field_calculations`
for each source operand and the corresponding EDSL question name. Each
later conditional replacement has its own name. A skipped replacement
forwards the previous value. A subsequent summary can show the final value
alongside the same scenario pictures used for the ratings.

This path supports parentheses, addition, subtraction, multiplication,
division and outer whole-number rounding with ties away from zero.
The compiler translates bounded tokens without running the source expression.
A missing operand or zero divisor leaves a blank, which fails ordered
comparisons. Check that convention with the author. Ambiguous same-row
dependencies, unbound references and other functions require review.

Conditional writes can add or subtract up to 32 integer terms drawn from
earlier bounded fields and integer constants. Each step needs a bounded
set of possible totals. A blank operand leaves the sum blank. A skipped
write preserves the earlier field. The existing two-term decimal addition
uses an exact lookup. All these operations read the values at the position
of the write, including after a shuffled page.

A single-writer category score can retain spaces and hyphens in its
exported field name. Use the exact key in the assignment's `fields` map
to find the corresponding compute question. The compiler resolves naming
collisions before generating rules. A full choice shuffle preserves
membership for `Displayed` tests. A subset or filtered list needs its
own evidence of exposure.

When the survey uses a redirect and the only advanced setting on a
terminal step is the override switch, the stop still applies. EDSL
suppresses the default redirect there and reports `review_redirect` in
`flow_endings`. Check `data.redirects_to_review` and `data.score_fields`
in the CLI. Keep strict import findings until the destination is resolved.

### Shuffled ratings for selected and unselected choices

For a single-answer Likert matrix, a row can test `Selected` or
`NotSelected` on a static choice list submitted in a preceding block.
The controller may be in an earlier direct block of the same sampled arm.
The importer filters stable row IDs before shuffling. It skips a grid with
no eligible rows unless an unconditional row remains. An unassigned arm
skips the entire sequence. Same-page dependencies, unresolved sources and
partial draws of the controlling choices still require review.

Check the guide from `ep surveys import-qsf` or `ep surveys show` with
`ep skills show edsl-surveys --reference references/selected-matrix-rows.md`.
Test empty, partial and complete selections in each arm.

A later grid can also test a submitted Likert cell on a previous page of
the same fixed block or in a preceding block. The importer resolves
`SelectableChoice/rowID/answerID` against the source labels. A checkbox
matrix tests membership in that row. For a single answer,
`SelectedAnswerRecode/rowID` compares the submitted column's numeric code
with the threshold. Use complete explicit codes or an intact default
scale numbered from 1 in order. A missing row satisfies neither selection
nor deselection. In a chain of corrections, edit the first answer and check
that an old answer on a newly hidden row cannot enable another question.
Unresolved source order remains a separate finding.

`ChoiceGroup/AllChoices?displayLogic=0` copies a static choice list from
multiple choice or rank order into a Likert matrix, form or choice question.
The target keeps its own order settings and codes. Inspect `copied_choices`
in the question mapping for the source ID and local IDs such as `x7`.
A source write-in contributes its label to a matrix or form. Entered text,
selected-only lists and dynamic chains require separate bindings.

A supported CAPTCHA inside a sampled block travels with its page. Publish
the returned Humanize settings to enable Turnstile. The report keeps the
verification notice, and an unsupported challenge still blocks the draw.

### Pick a shuffle and retain the last page assignment

A pick-one draw can contain full permutations with conditional groups.
The parent reserves one alternative. The selected permutation keeps its
own order and the conditions on the pages inside it. A full permutation
needs no second allocation because all eligible groups participate.

When each group or branch ends in literal embedded data after ordinary
blocks, the importer computes the eligible pool and uses the saved block
positions to take the last eligible write to each field. An omitted arm
forwards the previous value. The CLI returns `data.shuffled_page_writes`
with the source IDs, field values, eligibility pool and order name.
Check the [construction example](../../skills/edsl-surveys/references/last-eligible-page.md)
with both page orders, a skipped final page and an omitted parent.

This mapping requires known writers. A read of the pending value within
the same permutation, a jump that could bypass the write, a dynamic
assignment or an unresolved guard still needs review.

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

## Repeated page shuffles

The importer validates complete question shuffles together when each pool
keeps its authored pages. It applies the saved orders before the enclosing
block draws. If the combined plan fails, it retries the individual draws
to preserve diagnostics and independent valid shuffles. Samples and draws
that change page boundaries still use individual validation.

### Empty forms and deleted inputs

A text-entry form with an explicit empty field list and order, optional
validation and free response disabled in the search settings can serve as
a display step. Inspect `data.forms_without_fields` in the CLI receipt. A
`SurveyMessage` records continuation only. Check that the author intended
a passage, especially if the text asks the participant to enter information.
A required live form missing its inputs still needs review.

For a single Trash placement, the importer keeps eligible empty forms and
required vertical single-choice questions in `archived_questions.input_templates`.
Inspect `data.input_templates` in the CLI receipt after importing with
`--include-archived-questions`. To reuse a deleted definition, supply
ordered IDs and distinct plain labels from the study records.

```python
from edsl.interop.qsf import restore_input_rows

template = report.archived_questions.input_templates["QID7"]
restored = restore_input_rows(template, {"8": "First example", "2": "Second example"})
print(restored.survey, restored.humanize_schema)
```

The helper returns a separate survey with one free-text question per form
field or one multiple-choice question. Inspect the original wording and
styling before launch. Form fields repeat the stem in plain text. The
original HTML remains available in the template.

### Count selected Hot Spot regions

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

### Supply missing targets for a deleted interaction

With `--include-archived-questions`, inspect `data.interaction_restoration`
and the original definitions in `archived_questions.interaction_templates`.
A deleted Like/Dislike Hot Spot can retain the rating scale but lack an
image and regions. A deleted Pick, Group and Rank question can retain its
groups but have no items. These templates require one unambiguous Trash
placement, explicit empty choices and no active validation. Other placements,
partial definitions, dynamic content and scripts require review.

To reuse an eligible template, supply the inputs from the study records.
For a new study the following examples use illustrative IDs, labels and
coordinates. Match the raster dimensions to the coordinate system.

```python
from edsl import FileStore
from edsl.interop.qsf import restore_group_rank, restore_hot_spot

bank = report.archived_questions.interaction_templates
ranking = restore_group_rank(bank["QID7"], {"8": "Train", "3": "Bus"})
rating = restore_hot_spot(
    bank["QID9"], graphic_id="IM_station", image=FileStore("station.png"),
    width=200, height=100,
    regions={
        "9": ("Entry", [(10, 10), (60, 10), (60, 50), (10, 50)]),
        "4": ("Exit", [(100, 10), (150, 10), (150, 50), (100, 50)]),
    },
)
```

Each helper returns a separate import result. Inspect `ranking.group_ranks`
for group and rank export codes. Retain `rating.scenario_list` with the
rating survey and its Humanize schema. Check the image and region positions
in Coopr. The live import and archived source remain unchanged.

### Recover a deleted slider follow-up to a matrix

A slider can ask a separate question for each row that received a
particular scale point in a required single-answer matrix. For a deleted
slider with a valid locator, `archived_questions.carry_forward_blocks`
contains a separate two-page survey. The matrix comes first and each
matching row keeps its own response name.

If a scale edit removed the referenced answer ID, inspect
`data.matrix_slider_restoration` after importing with
`--include-archived-questions`. The report keeps both definitions and
the unresolved locator. A number at the end of the locator is an ID.
Its position on the old scale may have changed.

```python
from edsl.interop.qsf import restore_matrix_sliders

template = report.archived_questions.matrix_slider_templates["QID12"]
# Use "7" only if the study records confirm this replacement.
pair = restore_matrix_sliders(template, answer_id="7")
print(pair.questions[-1]["carried_matrix_rows"])
```

Use the returned survey with its own Humanize schema. Test no matches,
one match and several matches. Check the visible labels, skip rules and
starting positions even when the source matrix shuffles. The helper
leaves both the original archive and live survey unchanged.

### Reuse a deleted checkbox with a changed matrix

A follow-up may ask about rows left unanswered on an earlier matrix. If a
later edit retired some rows, the deleted checkbox can still specify their
positions in a shuffle or a fixed tail. Import with
`--include-archived-questions` and inspect `data.matrix_followup_restoration`.
It lists retired IDs and the current IDs that lack a slot. The two lists
do not establish which IDs correspond.

```python
from edsl.interop.qsf import restore_matrix_followup

template = report.archived_questions.matrix_followup_templates["QID12"]
# Example only. Confirm each replacement against the study records.
pair = restore_matrix_followup(template, row_map={"4": "18", "8": "21"})
print(pair.questions[-1]["unselected_matrix_rows"])
```

Map each retired ID exactly once using strings without the optional `x`
prefix. Use the returned survey and its own Humanize settings to test the
pair on separate pages. Answer enough rows to show the follow-up and check
that only unanswered rows remain. Repeat with a fixed row answered and
with all rows answered. The original archive and live survey stay unchanged.

### Follow up on the highest or lowest entered number

A respondent selects a fixed number of choices, enters a number for each
on a separate page and sees the lowest or highest entries on the next
page. The QSF importer keeps each picture attached to its answer key.
It compares numbers among the current selections. Zero is a number.
A previously rated choice drops out if the respondent deselects it.
Repeated ranks are allowed when the source has no rank validation.
EDSL offers all ties in source order. Confirm that tie policy with the
author before fielding an imported design.

Check `data.rank_extremes` for the source checkbox, number boxes,
direction and recodes. A choice ID of `7` becomes `xx7` after the two
carry-forward steps. For an archived chain, use the named entry in
`report.archived_questions.carry_forward_blocks` with its own ScenarioList
and Humanize settings. Run
`ep skills show edsl-surveys --reference references/sampled-options.md`
for a construction example.

### Repeat a public response code

An active prompt containing `${e://Field/ResponseID}` can use one saved
`QuestionRandom` answer. Check `data.response_ids` after running
`ep surveys import-qsf`. Each record names the result column in `question`
and the source placements in `source_ids`. A field declaration, a web
service that might write that name or an authored script prevents this
automatic binding.

The importer creates a new code for each response. The code has an
`R_` prefix and 16 random letters and digits. A refresh or a later
message in the same response reads the stored value. It is independent
of historical Qualtrics IDs and Coopr session credentials. It can be
visible before submission. Verify completion against submitted results.

Review every entry in `external_source_ids`. A code in a displayed URL
can link responses across services. The importer leaves unsupported
frames as text and does not send the code to another site. Verify the
destination, consent and the external workflow before launch.

### Display a participant completion code

Check `data.completion_code_providers` after running `ep surveys import-qsf`.
A descriptive text block or an optional radio question with no choices
can end in a TurkPrime DynamicKey frame. EDSL preserves the instructions
as a `SurveyMessage` and sets `completion_code_provider` to `"turkprime"`
for Humanize. Coopr displays the fixed CloudResearch frame below them.
The code stays with the provider. EDSL never uses an old code from a
different editor draft.

This mapping accepts the fixed HTTPS DynamicKey path on the original
TurkPrime host and its CloudResearch destination, with no query parameters.
It requires a full-width frame 200 pixels high. Check the placement on
every eligible route, then test the provider in a recruited session.
Browser privacy settings may prevent the participant from receiving a code.

### Collect numbers for items below a rank cutoff

Suppose a respondent ranks five options, then rates each option outside
their top two. A required drag ranking followed on a new page by
`ChoicesWithValuesGreaterThan?v=2` creates three required number boxes.
The test uses positions 3 through 5 in the submitted ranking. Shuffling
the initial list leaves the answer keys unchanged. Check
`data.rank_thresholds` for the source ID, cutoff and row names.
A cutoff of zero includes all options. A cutoff equal to the list length
skips the follow-up. Both pages must be in the same ordered block.

An empty `?v=` leaves the cutoff unknown. A live question needs review.
If both questions are in the trash, use `--include-archived-questions`
and inspect `data.rank_threshold_restoration`. After confirming the
cutoff with the author, build a separate survey from the saved pair.

```python
from edsl.interop.qsf import restore_rank_threshold

template = report.archived_questions.rank_threshold_templates["QID12"]
pair = restore_rank_threshold(template, threshold=2)  # Confirmed for this example
print(pair.questions[-1]["rank_threshold"]["rows"])
```

Test a ranking and its reverse after reopening the survey. The model
runner returns an ordered list of labels. Coopr records a position for
each label. The same items should qualify in both runs.

### Recover a deleted copy with broken references

A deleted question can request all choices from an ID that now names a
graphic or timer. Timing columns are measurements, so they cannot supply
answer labels. With `--include-archived-questions`, inspect
`data.choice_copy_restoration`. The entry with an empty list of tested IDs
supplies the bank. Each other entry names a question and its option IDs
used in a display test. The saved template keeps the old questions intact.

```python
from edsl.interop.qsf import restore_choice_copy

template = report.archived_questions.choice_copy_templates["QID12"]
# recovered maps original question IDs to confirmed multiple-choice SQ payloads.
pair = restore_choice_copy(template, questions=recovered)
print(pair.questions[-1]["copied_choices"])
```

Use complete payloads from the source study. The helper builds a separate
survey with the source first, then the display controllers and finally the
copy. Check the order of the options. Exercise each display condition with
the controlling question skipped, shown and left blank, and answered.
If the original sources are unknown, retain the template for later review.

### Reuse the scale from a deleted question

Qualtrics can leave a stem, scale and start positions in Trash after every
row has been deleted. With `include_archived_questions=True`, inspect
`report.archived_questions.scale_templates`. A row template needs exactly one
Trash placement, an explicitly empty choice list and order, and a static
horizontal slider, single-answer Likert scale or bipolar scale. Dynamic choices, custom
validation and display conditions require review. Live and unused-block
questions never become scale templates.

```python
from edsl.interop.qsf import restore_scale_rows

template = report.archived_questions.scale_templates["QID12"]
restored = restore_scale_rows(template, {"7": "Clarity", "2": "Accuracy"})
print(restored.survey, restored.humanize_schema)
```

Provide distinct plain labels in display order. Each row ID is a string.
A slider start position follows its ID even after reordering. A handle
position alone supplies no answer. Check the new survey and its companion
settings together. The original survey and the archive retain zero rows
for that definition. Verify any historical row labels against study records
before trying to reproduce the old instrument.

### Restore a deleted grid with shuffled rows

For a single-answer Likert grid, inspect `data.shuffled_scale_rows` after
`ep surveys import-qsf --include-archived-questions`. The separate
`archived_questions.scale_templates` record retains the original shuffle
and response scale. Supply each ID in `row_ids` exactly once. An empty
list means the grid shuffled all rows without saving a pool. Supply the
row IDs and labels for your new use. Surplus shuffle slots do not create
extra rows. Keep `unbound_export_tags` for comparison with the source.
Those tags alone cannot establish that a row belonged to the pool.

When `column_order_required` is true the grid's advanced column layout
is absent. Confirm the policy for reuse. For example, suppose the pool
contains IDs 2 and 7 and the author confirms a fixed scale.

```python
from edsl.interop.qsf import restore_scale_rows

grid = restore_scale_rows(template, {"2": "Accuracy", "7": "Clarity"}, column_order="fixed")
```

Use `"shuffle"` for shuffled scale points or `"random_direction"` to draw
the forward or reversed scale. Random direction keeps the exported
consistency setting. Omit `column_order` when the scale already has an
order. Reload the survey and verify that rows shuffle, the chosen column
policy holds and required answers stay attached to their row labels.
These choices apply only to the new survey. The archive preserves the
missing layout. Dynamic rows and columns need their own source bindings.

For a deleted bipolar grid, check `data.bipolar_row_templates` in the CLI
output. Supply both endpoints for each row in their original left-to-right
order. For example, `restore_scale_rows(template, {"7": "Cold:Hot"})` keeps
the pair together as one matrix row. Verify the column order and whether
partial answers are allowed. The saved scale cannot recover missing endpoints.

A deleted Likert grid can instead retain its rows and have empty
`Answers` and `AnswerOrder`. Check `data.scale_restoration` in the CLI
receipt for the right helper. For a single-answer or dropdown grid use
`restore_scale_columns(template, {"9": "Rarely", "2": "Often"})` from
`edsl.interop.qsf` with your own ordered answer IDs and labels. The
separate matrix preserves the row order and any full row shuffle. Dropdown
rows render as single-choice rows. The importer never invents a missing scale.

One non-default column caption becomes a scale title on restoration. Two
captions accompany the first and last displayed options in the prompt.

A deleted Profile grid may retain numbered cells in every row while
`AnswerOrder` contains different IDs. Its template keeps both inventories.
Use `restore_profile_columns(template, {"2": "1", "7": "2"})` when study
records confirm that answer 2 belongs to the first stored cell and answer 7
to the second. Each cell key must be used once. The helper builds a
separate matrix and leaves the deleted source unchanged.

### Supplying a referenced library block

A second export can supply a **specific block** at the original location.
Use the local block ID from `data.missing_library_blocks` and the ID of
the corresponding block in the supplied file.

```sh
ep surveys import-qsf main.qsf --library-block BL_screen library.qsf BL_saved -o study.ep
```

```python
from edsl.interop.qsf import import_qsf

report = import_qsf(
    "main.qsf",
    library_blocks={"BL_screen": ("library.qsf", "BL_saved")},
)
print(report.library_blocks["BL_screen"]["question_ids"])
```

Repeat the flag for each block. EDSL copies the selected block's questions,
page breaks and options, keeps the host's flow and leaves both exports
unchanged. Question IDs have to agree with existing branch references.
Check the supplied IDs against the source before fielding. A library
reference alone cannot establish missing wording, answers or consent.
The same mapping works with `Survey.from_qsf`.

The target must be an empty block with both library identifiers. Inspect
`data.library_blocks` for the original library, reference and supplied
block IDs. The donor's survey flow and unrelated questions are ignored.
A question ID collision, conflicting layout option, nested reference or
missing definition stops the binding. Other unresolved references retain
their diagnostics. A `ReferenceSurvey` needs its own survey flow.

### Survey library references and nearby fields

Check `data.missing_library_surveys` after `ep surveys import-qsf`. It lists
Flow IDs where a survey library reference has no flow or its outline names
blocks missing from the QSF. The `LibrarySurvey` diagnostic includes the
library survey ID. Obtain the missing definitions and preserve the original
placement before testing the full route.

An opaque action elsewhere in the survey can prevent the importer from
establishing a field's value. A root declaration that writes plain constants
immediately before a branch still determines comparisons on those fields.
Inspect `data.adjacent_field_branches` for the source step, branch, fields
read and resulting predicate. The importer leaves later reads for separate
analysis. The library warning remains even when this predicate resolves.

For shuffled groups of fixed pages a submitted Likert answer can filter
rows in a subsequent block of the same group. The group can move as a unit.
A sibling group cannot supply that answer.

### Linked dropdowns with missing labels or missing trees

For a live drill-down (`DD/DL`), `ChoiceOrder` defines the menus and export
columns. `AnswerMap` defines which answers a respondent can reach. A single
menu with a blank caption can use the plain question text. A separately
coded empty cell at the final level appears as `(blank)` only when it is
the sole child of its parent. Choosing it exports that cell's ID. Stopping
at the parent on an optional question leaves the final column empty.
Check the question's `notes` in the import report for these decisions.
Ambiguous blank siblings, broken paths and absent live trees need review.

Branches and display conditions can test a menu answer by its source ID
(`q://QID7/SelectableAnswer/13`). If 13 identifies East, both `East` and
`East ~ Center` match. `Eastern` and `West ~ Center` do not. A test for the
leaf matches only its own path. With no submission, neither `Selected` nor
`NotSelected` fires. An unknown answer ID or a conflicting locator needs review.

When a deleted question still defines menus but contains neither `Answers`
nor `AnswerMap`, import with `--include-archived-questions`. Inspect
`data.drill_down_templates` for its source ID. Supply the original answer
IDs and plain paths in sibling order, with each parent before its children.

```python
from edsl.interop.qsf import restore_drill_down

template = report.archived_questions.drill_down_templates["QID7"]
restored = restore_drill_down(template, {
    "1": "East", "2": "East ~ Center",
    "3": "West", "4": "West ~ Center",
})
```

This example assumes two menus. The result contains a separate survey
and Humanize settings. The original survey and deleted template stay
unchanged. Only use verified answer IDs and labels when restoring a study.
