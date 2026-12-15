---
name: edsl-shared-state
description: Design, validate, run, and inspect EDSL shared-state machines for durable state shared across interviews. Use when responses update common state, adaptive mechanisms, balanced randomizers, quotas, or scoped group state are required.
tags: [edsl, shared-state, state-machine]
---

# EDSL shared state

For a new design, run `ep surveys randomization-guides --brief "DESCRIBE THE DRAW"` before creating a file. Omit `--brief` to list all designs. Choose the closest brief in `data.guides` and run its `show_command`. Identify what moves, which items are eligible, and whether counts must balance across people. Rehearse the saved design and compare the assigned items with those actually shown.

To [balance two of five questions](references/balanced-question-samples.md), reserve two IDs and shuffle the entire bank. Skip the other three using the reservation. When shuffling sections, move the reservation together with its questions. Check both section orders and the visible pair after reopening.

To [balance up to two eligible blocks](references/eligible-block-samples.md), filter before reserving, skip an empty pool and opt into `allow_shortfall` for a smaller pool. Rehearse each pool size after saving.

To [reassign after a quota fills](references/quota-fallback.md), save the original assignment, check the counter and route on a separate destination. Count only the destination reached.

When [balancing only arms with open quotas](references/quota-filtered-draws.md), read the counters before allocation, test the empty pool, then record completions only for the chosen arm.

For [balanced images within groups](references/stratified-images.md), keep counters separate and use both the group and the saved code to select the same image on later pages.

For [arm-specific passages and matrix labels](references/treatment-scales.md), derive both from one reservation and render each arm before launch.

If the brief asks for equal odds on each visit, [screen before a uniform draw](../edsl-surveys/references/screened-draws.md). To [balance one assignment across people](references/balanced-arms.md), screen before reserving. Count the writes and the offers shown separately. For [balance within strata](references/stratified-randomizers.md), check counts in each stratum separately.

For [screening without a saved response](../edsl-human-survey/references/discard-on-exit.md), place the record step after the exit and check that the discarded path never writes. Discarding the response cannot undo a counter update.

For a quota check inside a shuffled section, use the [moving quota example](references/moving-quotas.md). Keep the read with its qualifying page. Guard the final write against a skipped read and test a blank answer before filling the quota.

When either of two answers qualifies, [check one quota across pages](references/multi-page-quotas.md). Check on the first match, then write once at completion. Rehearse both pages and an unqualified visitor.

For eligibility supplied by a panel, [check the quota for a recipient segment](references/recipient-quotas.md). Rehearse an open segment, a full segment, a different segment and a missing column.

To mix a study-wide stop with a segment-specific follow-up, use the [mixed quota example](references/mixed-quotas.md). Test the segment filling first, then the whole study. Check the writes on both counters at each exit.

For an [entry limit with segment totals](references/mixed-quotas.md), let only the overall threshold close admission. For [checks on repeated branch visits](references/multi-page-quotas.md), pair the reached page with its own exit marker.

To close new sessions based on completed interviews, check the quota before the first question and configure Humanize `survey.entry_quota`. For a segment-specific screen after a qualifying answer, read after the screener and record at the qualifying exit. See the [completion quota recipe](references/completion-quotas.md) for a saved survey and three rehearsals.

For shuffled rounds from disjoint story pools, use one allocator per pool. See the [interleaved rounds example](references/interleaved-rounds.md).

For randomization without repeats across rounds from one pool, use one allocator with separate round IDs. The shared history prevents repeats even when some rounds are uniform and others balanced. See [distinct rounds example](references/distinct-rounds.md).

For stratified randomization, balance treatments separately within each group. Put a skip rule on each reservation, carry the selected answer forward and check counts within each group. See the [stratified randomizers example](references/stratified-randomizers.md).

When a screener limits the choices and each group needs independent counts, guard each group’s reservation and pass it the respondent’s eligible IDs. Check the empty pool, forced choices and counts per group. See the [example with two stores](references/eligible-by-group.md).

After a screener, list the eligible alternatives before reserving a place. Skip the draw for an empty list. Follow the [eligible randomizers example](references/eligible-randomizers.md) and check `eligible_question` with `ep surveys show`.

When all items in each assigned topic must appear in random order, use the [balanced topics with shuffled questions example](references/balanced-section-shuffles.md). Set the number of topics on the allocator alone. Check that each topic’s questions stay together. For one assigned arm, compare its ID directly with the saved answer. The recipe covers both assignment sizes.

When only the outer draw must balance and each topic shows a subset of items, use the [mixed nested example](references/mixed-nested-draws.md). Reserve topics once, guard every child question by topic and sample items uniformly within the selected topic. Verify counts at each level separately.

When every respondent gets a sample from **each** category, [shuffle independent balanced samples](references/independent-samples.md). Keep each allocator with its flags. Use a full outer shuffle and check retry assignments and downstream questions.

To balance exposure across respondents with nested randomizers (Qualtrics “Evenly Present Elements”), reserve a sample only on entry to its own section. Counts track reservations, so check actual exposure separately. Inspect the saved assignment separately from the pages served. Use the [balanced nested randomizers example](references/balanced-randomizers.md) to build both draws from a brief and rehearse nine respondents. Inspect `data.balanced_allocations` with `ep surveys show`. For uniform sampling or QSF import, run `ep skills show edsl-surveys --reference references/nested-randomizers.md`.

Use shared state when multiple interviews need to read or update durable, typed
state through explicit transitions. Keep the machine definition, its scope, and
its storage backend conceptually separate:

- `Machine` defines fields, commands, requirements, views, and completion rules.
- `SharedState` groups named machines into one state space.
- `SharedStateMap` selects a separate state space for each scope key.
- A runner or workflow backend persists state as the work executes.

Start from the invariant the mechanism needs to enforce, then express it in a
machine. Machine definitions are serializable data; do not put Python callbacks
or model calls inside a machine. Validate definitions and capability requirements
before executing them. See [machine design and scopes](references/machines-and-scopes.md).

For survey integration, attach state reads, questions, and writes in execution
order. Use typed answer references such as `question.answer`, not strings that
look like Python expressions. Pick a stable scope key for the participants who
share state, and reuse the same serialized state map when resuming a run. See
[survey execution and state provenance](references/survey-execution.md).

Use the [worked examples](references/examples.md) for a small Machine and a
survey integration pattern. Fetch it with
`ep skills show edsl-shared-state --reference references/examples.md`.

The `ep` CLI can validate, inspect, and locally simulate serialized Machine JSON,
then inspect shared-state bindings in saved Results. It does not author a full
Machine interactively or persist the `state simulate` dry run. See
[shared-state CLI commands](references/cli.md).

This feature is experimental and versioned. Prefer the installed EDSL package's
schemas, CLI help, and matching references over examples from another release.
For multi-step assignment, branching, Humanize delivery, or respondent-level
workflow recovery, use `edsl-orchestration`; a workflow may use shared state as
one of its coordination mechanisms.
