---
name: edsl-results-validation
description: Audit assignment coverage, exposure and answer completeness in saved Results. Compare simulated and human responses, draw stratified review samples, and verify reporting denominators.
tags: [edsl, results, human-data, validation, analysis]
---

# Audit saved Results

```bash
ep results check-survey responses.ep --against planned.ep
ep results check-assignments responses.ep --against planned.ep --iterations 2
ep results outcomes responses.ep --question choice --column scenario.visit
```

Use the planned iteration count. Coverage checks the joint agent, scenario, model and iteration. A duplicate can mask a missing assignment in the total count. `outcomes` distinguishes skips, failures and missing evidence using saved task and validation records.

For checks against held-out margins use `edsl:edsl-results-weighting`.

## Exposure and denominators

- `ep results exposure responses.ep --question shade --question lights` distinguishes presentation from completion order. Concurrent model answers can finish out of order. Keep ties and missing evidence explicit.
- `ep results rate results.ep --column answer.services --all-options --group-by agent.branch -o rates.csv` uses the saved menu, including zero-count choices. Empty checkbox lists count as answered. Nulls are excluded from the default answered base.
- Use `--denominator filtered` for all eligible interviews and `--filter` to specify eligibility or wave. Use `--among-offered` for people with a confirmed display, recorded menu and submitted answer. An option never offered has a blank percentage.
- `--weight agent.survey_weight` adds represented bases. Report actual `answered` alongside `answered_weight` or `total_weight`. A zero-weight reply counts as a reply. A zero weighted base yields a blank percentage.
- For item completion by wave, use the [exposure and answer audit](references/item-completion.md). The [numeric audit script](scripts/item_completion.py) takes known complete exposure lists, counts zero-valued answers and includes unseen items.

## Compare model predictions to human labels

To check agreement with human reviewers, first decide whether one label is the reference.

- **Reference labels in saved Results.** Use `ep results classification` to measure prediction accuracy. For two Results files, use `ep results classification predictions.ep --prediction answer.category --against reviewed.ep --reference answer.human_label --on scenario.record_id`. For two columns in one file, omit `--against` and `--on`.
- **Peer ratings in saved Results.** When neither rater is the reference, use `ep results agreement ratings.ep --column answer.first --column answer.second`. See `edsl:edsl-results-classification` for long-format ratings and kappa.
- **External CSV labels.** Use `ep results sql predictions.ep --table reviews human_labels.csv --describe` to inspect both inputs. Match human labels by record ID, for example `self.[scenario.record_id] = reviews.record_id`. Preserve leading zeros and include IDs from both inputs when reporting unmatched records.

Check for missing and duplicate IDs before joining. Count agreement only for complete pairs and report unmatched records and blank labels separately. Use a stable study ID. `agent.name` is the stored name or null. `agent.agent_name` can generate a different display label on a subset. `scenario.scenario_index` is job-local.

## Compare distributions

Compare simulated and human distributions on compatible wording, options, scale direction, routing and stimuli.

For repeated respondents or scenarios, resample at the independent unit. A human split-half distance is a descriptive noise reference. A positive bootstrap interval for a nonnegative distance alone cannot establish a difference.

## Sample for review

```bash
ep results sample visits.ep --filter "answer.followup == 'Yes'" --group-by scenario.site --rows 3 --seed 41 -o review.ep
```

The sampled Results retain complete selected interviews and the survey. The receipt gives eligible and sampled counts per stratum. Different seeds can produce overlapping packets.

## Summaries and evidence

`ep results review results.ep --column answer.choice --column answer.rating --group-by agent.district` returns counts and numeric means. Repeated grouping flags produce pooled and joint summaries. Inspect `numeric_counts`, `groups_truncated` and `values_truncated` before reporting denominators or complete tables.

For model pairing, roster joins, event-log overlaps or structured-answer exports, see [Results queries and handoffs](references/queries-and-handoffs.md). For verbatim respondent turns and original paragraph breaks see [interview quotes](references/interview-quotes.md). For recorded fresh, cached or unknown costs see `edsl:edsl-surveys-cost`.
