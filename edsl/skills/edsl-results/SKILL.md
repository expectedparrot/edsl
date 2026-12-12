---
name: edsl-results
description: Inspect, summarize, and export saved EDSL Results, including response counts, rating distributions, and feedback themes.
tags: [edsl, results, analysis]
---

# Read saved answers

```bash
ep results sql results.ep --describe
ep results sql results.ep --query "SELECT [answer.rating], [answer.comments] FROM self" --preview-rows 5
ep results sql results.ep --query-file report.sql -o report.csv --preview-rows 5
```

Compute from SQLite rows (table `self`) or process `select` JSON directly. Avoid transcribing previews. With `ep results select`, repeat `--column` for aligned fields, or use `--field answer.rating Rating` for a CSV heading. `--limit` restricts returned rows. For mixed forms, pair `[answer.NAME]` with `[question_type.NAME_question_type]` on each row.

- For grouped or weighted percentages use `ep results rate --help`. `--all-options` includes unused choices. Add `--among-offered` for respondent-specific menus.
- For recorded display, add `--exposure NAME` to `ep results sql`. Keep unknown `[presented.NAME]` separate from false, regardless of the answer.
- For Humanize events use `ep results event-summary` with full downloads. For coverage, failures and denominators see `edsl:edsl-results-validation`.

`ep validate --file results.ep` checks deserialization and reports row count and question names.

## Rake survey weights

Prepare one respondent row per ID, with the base weight and a categorical column for each target margin. Create joint categories explicitly. Document missing-value assignments and any pooling of sparse groups, and aggregate their target shares consistently.

```bash
ep results rake respondents.csv --targets targets.csv --id-field respondent_id --base-weight base_weight --cap 4 -o candidates.csv
```

Targets have `variable,category,target_share` columns. Choose a cap for the study and compare it with the unbounded fit. Inspect each margin’s unweighted, target and final shares. Report maximum weight relative to the mean, Kish design effect, effective sample size and the largest target miss before and after bounding. Explain how the choice trades target fit against variance. When the cap conflicts with a target, the CLI reports the discrepancy. The output CSV contains both weight columns so the analysis can select its policy explicitly.
