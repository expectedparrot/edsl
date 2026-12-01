---
name: edsl-surveys
description: EDSL question types, survey composition, answer piping, memory, and implementation patterns.
tags: [edsl, surveys]
---

# Build an EDSL survey

Web presentation and respondent navigation (pages, styling, the Back button) are configured in a Humanize schema. Use `ep humanize schema create --help` for local edits to those settings.

Use this skill for EDSL API questions about survey construction and for implementing survey objects. Check installed-version help and schemas when CLI details may differ.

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

For an integration or codebook, `ep surveys response-schema survey.ep QUESTION...` shows the saved response records, including nested fields and option values. Use `--output contracts.json` for a mapping of question names to independent JSON Schemas. Cross-field rules such as ordered endpoints and allocation totals can require `check-answers`.

Choose the grid type by the answer you need for **each row**. For one rating per row,
use `matrix`. Its rows can come from an earlier checkbox through
`--param 'question_items={{ used.answer }}'`. For several selections per fixed
row, use `checkbox_matrix`. Compare the related types with
`ep schema show --question-type checkbox_matrix`.

EDSL questions are stateless by default. When a later question depends on an earlier choice, pipe each relevant answer into its question text with `{{ question_name.answer }}` or use an appropriate memory mode. Do not add unrelated prior answers.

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

For detailed API behavior, use [survey reference](references/survey-reference.md), [full reference](references/full-reference.md), [composition contracts](references/composition-contracts.md), and [probabilistic responses](references/probabilistic-responses.md).

Related EDSL guidance: `edsl:edsl-quirks` and `edsl:edsl-study-files`.

Optional EP Agent cross-references may appear as `ep-agent:<skill-name>`. They describe research workflows or platform processes and are not part of the EDSL API.

When field notes identify an older draft by wording or ordered choices, use `ep surveys find-revisions pilot.ep --question '{"question_text":"Why?"}' --output appendix.ep`. Include all known fields for one question in the same JSON object. Repeat `--question` for another question. Check `match_count` and cite the original commit. Only a unique match can be exported.

For a review of the last survey save, run `ep surveys diff SURVEY.ep`. To compare two supplied versions, use `ep surveys diff approved.ep revision.ep`. For several incoming copies, run `ep surveys diff approved.ep north.ep east.ep west.ep`.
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
