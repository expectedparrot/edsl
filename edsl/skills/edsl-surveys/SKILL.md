---
name: edsl-surveys
description: EDSL question types, survey composition, answer piping, memory, and implementation patterns.
tags: [edsl, surveys]
---

# Build an EDSL survey

Use this skill for EDSL API questions about survey construction and for implementing survey objects. Check installed-version help and schemas when CLI details may differ.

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

To present a saved survey in a terminal, run `ep surveys show survey.ep --markdown`. Add `--with-question-names` or `--with-question-types` to label the headings. Add `--expand-options` to list every dropdown choice. On success, stdout is Markdown you can include directly in your reply. Use `ep surveys show survey.ep` for the JSON summary.

For detailed API behavior, use [survey reference](references/survey-reference.md), [full reference](references/full-reference.md), [composition contracts](references/composition-contracts.md), and [probabilistic responses](references/probabilistic-responses.md).

Related EDSL guidance: `edsl:edsl-quirks` and `edsl:edsl-study-files`.

Optional EP Agent cross-references may appear as `ep-agent:<skill-name>`. They describe research workflows or platform processes and are not part of the EDSL API.
