---
name: edsl-surveys
description: EDSL question types, survey composition, answer piping, memory, and implementation patterns.
tags: [edsl, surveys]
---

# Build an EDSL survey

Use this skill for EDSL API questions about survey construction and for implementing survey objects. Check installed-version help and schemas when CLI details may differ.

EDSL questions are stateless by default. When a later question depends on an earlier choice, pipe each relevant answer into its question text with `{{ question_name.answer }}` or use an appropriate memory mode. Do not add unrelated prior answers.

To present a saved survey in a terminal, run `ep surveys show survey.ep --markdown`. Add `--with-question-names` or `--with-question-types` to label the headings. Add `--expand-options` to list every dropdown choice. On success, stdout is Markdown you can include directly in your reply. Use `ep surveys show survey.ep` for the JSON summary.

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
