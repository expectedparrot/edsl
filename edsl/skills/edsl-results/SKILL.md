---
name: edsl-results
description: Inspect, summarize, and export saved EDSL Results, including response counts, rating distributions, and feedback themes.
tags: [edsl, results, analysis]
---

# Read saved answers

```bash
ep results columns --file results.ep
ep results select --file results.ep --column answer.rating --column answer.comments
ep results export results.ep --column answer.rating --column answer.comments --output answers.csv
```

Repeat `--column` for aligned fields. To set a CSV heading explicitly, use `--field answer.rating Rating`. `select` returns JSON by default or raw CSV with `--csv`. `--limit` restricts the rows returned. `ep validate --file results.ep` checks deserialization and reports row count and question names. Assignment coverage, failed answers and exposure denominators require `edsl:edsl-results-validation`.

Use `ep results event-summary` with full Humanize event downloads for respondent-level event counts. For custom joins and grouped reports use `ep results sql results.ep --query-file analysis.sql --output report.csv`.

## Rake survey weights

Prepare one respondent row per ID, with the base weight and a categorical column for each target margin. Create joint categories explicitly. Document missing-value assignments and any pooling of sparse groups, and aggregate their target shares consistently.

```bash
ep results rake respondents.csv --targets targets.csv --id-field respondent_id --base-weight base_weight --cap 4 -o candidates.csv
```

Targets have `variable,category,target_share` columns. Choose a cap for the study and compare it with the unbounded fit. Inspect each margin’s unweighted, target and final shares. Report maximum weight relative to the mean, Kish design effect, effective sample size and the largest target miss before and after bounding. Explain how the choice trades target fit against variance. When the cap conflicts with a target, the CLI reports the discrepancy. The output CSV contains both weight columns so the analysis can select its policy explicitly.
