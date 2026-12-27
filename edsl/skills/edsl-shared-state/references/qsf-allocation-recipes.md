# Qualtrics import recipes for shared state

Short pointers for designs that come up when importing Qualtrics surveys. Each links to a worked reference.

For a new design, run `ep surveys randomization-guides --brief "DESCRIBE THE DRAW"` before creating a file. Omit `--brief` to list all designs. Choose the closest brief in `data.guides` and run its `show_command`. Identify what moves, which items are eligible, and whether counts must balance across people. Rehearse the saved design and compare the assigned items with those actually shown.

To [balance two of five questions](balanced-question-samples.md), reserve two IDs and shuffle the entire bank. Skip the other three using the reservation. When shuffling sections, move the reservation together with its questions. Check both section orders and the visible pair after reopening.

To [balance up to two eligible blocks](eligible-block-samples.md), filter before reserving, skip an empty pool and opt into `allow_shortfall` for a smaller pool. Rehearse each pool size after saving.

To [reassign after a quota fills](quota-fallback.md), save the original assignment, check the counter and route on a separate destination. Count only the destination reached.

When [balancing only arms with open quotas](quota-filtered-draws.md), read the counters before allocation, test the empty pool, then record completions only for the chosen arm.

For [balanced images within groups](stratified-images.md), keep counters separate and use both the group and the saved code to select the same image on later pages.

For [arm-specific passages and matrix labels](treatment-scales.md), derive both from one reservation and render each arm before launch.

If the brief asks for equal odds on each visit, screen before a uniform draw (`ep skills show edsl-surveys --reference references/screened-draws.md`). To [balance one assignment across people](balanced-arms.md), screen before reserving. Count the writes and the offers shown separately. For [balance within strata](stratified-randomizers.md), check counts in each stratum separately.

For screening without a saved response (`ep skills show edsl-human-survey --reference references/discard-on-exit.md`), place the record step after the exit and check that the discarded path never writes. Discarding the response cannot undo a counter update.

For a quota check inside a shuffled section, use the [moving quota example](moving-quotas.md). Keep the read with its qualifying page. Guard the final write against a skipped read and test a blank answer before filling the quota.

When either of two answers qualifies, [check one quota across pages](multi-page-quotas.md). Check on the first match, then write once at completion. Rehearse both pages and an unqualified visitor.

For eligibility supplied by a panel, [check the quota for a recipient segment](recipient-quotas.md). Rehearse an open segment, a full segment, a different segment and a missing column.

To mix a study-wide stop with a segment-specific follow-up, use the [mixed quota example](mixed-quotas.md). Test the segment filling first, then the whole study. Check the writes on both counters at each exit.

For an [entry limit with segment totals](mixed-quotas.md), let only the overall threshold close admission. For [checks on repeated branch visits](multi-page-quotas.md), pair the reached page with its own exit marker.

To close new sessions based on completed interviews, check the quota before the first question and configure Humanize `survey.entry_quota`. For a segment-specific screen after a qualifying answer, read after the screener and record at the qualifying exit. See the [completion quota recipe](completion-quotas.md) for a saved survey and three rehearsals.

For shuffled rounds from disjoint story pools, use one allocator per pool. See the [interleaved rounds example](interleaved-rounds.md).

For randomization without repeats across rounds from one pool, use one allocator with separate round IDs. The shared history prevents repeats even when some rounds are uniform and others balanced. See [distinct rounds example](distinct-rounds.md).

For stratified randomization, balance treatments separately within each group. Put a skip rule on each reservation, carry the selected answer forward and check counts within each group. See the [stratified randomizers example](stratified-randomizers.md).

When a screener limits the choices and each group needs independent counts, guard each group’s reservation and pass it the respondent’s eligible IDs. Check the empty pool, forced choices and counts per group. See the [example with two stores](eligible-by-group.md).

After a screener, list the eligible alternatives before reserving a place. Skip the draw for an empty list. Follow the [eligible randomizers example](eligible-randomizers.md) and check `eligible_question` with `ep surveys show`.

When all items in each assigned topic must appear in random order, use the [balanced topics with shuffled questions example](balanced-section-shuffles.md). Set the number of topics on the allocator alone. Check that each topic’s questions stay together. For one assigned arm, compare its ID directly with the saved answer. The recipe covers both assignment sizes.

When only the outer draw must balance and each topic shows a subset of items, use the [mixed nested example](mixed-nested-draws.md). Reserve topics once, guard every child question by topic and sample items uniformly within the selected topic. Verify counts at each level separately.

When every respondent gets a sample from **each** category, [shuffle independent balanced samples](independent-samples.md). Keep each allocator with its flags. Use a full outer shuffle and check retry assignments and downstream questions.

To balance exposure across respondents with nested randomizers (Qualtrics “Evenly Present Elements”), reserve a sample only on entry to its own section. Counts track reservations, so check actual exposure separately. Inspect the saved assignment separately from the pages served. Use the [balanced nested randomizers example](balanced-randomizers.md) to build both draws from a brief and rehearse nine respondents. Inspect `data.balanced_allocations` with `ep surveys show`. For uniform sampling or QSF import, run `ep skills show edsl-surveys --reference references/nested-randomizers.md`.
