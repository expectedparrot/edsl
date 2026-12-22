---
name: edsl-results
description: Inspect, summarize, and export saved EDSL Results, including response counts, rating distributions, and feedback themes.
tags: [edsl, results, analysis]
---

# Read saved answers

For item diagnostics and scale reliability see `edsl:edsl-survey-pretesting`.

```bash
ep results sql results.ep --describe
ep results sql results.ep --query "SELECT [scenario.region] AS region, COUNT([answer.rating]) AS replies, AVG([answer.rating]) AS mean_rating FROM self GROUP BY 1" -o report.csv
ep results sql results.ep --table report report.csv --query "SELECT (SELECT SUM(replies) FROM report) AS exported, COUNT([answer.rating]) AS expected FROM self"
```

SQL JSON previews default to 20 rows. In scripts, use `--all-rows` and check `data.truncated`. For large tables use `--query-file report.sql -o report.csv`. Join waves on stored IDs (`[agent.name]` can be null, `[agent.agent_name]` can be generated).

With `ep results select`, repeat `--column` for aligned fields. `--limit` restricts returned rows. To set a CSV heading, use `ep results export results.ep --field answer.rating Rating -o report.csv`. For mixed forms, pair `[answer.NAME]` with `[question_type.NAME_question_type]` on each row.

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
