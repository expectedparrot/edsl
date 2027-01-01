---
name: edsl-results
description: Inspect saved survey Results, export responses, and summarize counts, rating distributions and feedback themes.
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

- For nested answers, SQLite or DuckDB exports and multi-survey sessions, see `edsl:edsl-results-database`. Start with `ep results sql results.ep --relational --describe`. Full databases can include sensitive prompts, replies and exception text. Use explicit `--column` selections before sharing.
- For SQL analysis of recorded prices, token counts, retries and failed calls, see `edsl:edsl-results-inference`.
- For grouped or weighted percentages use `ep results rate --help`. `--all-options` includes unused choices. Add `--among-offered` for respondent-specific menus.
- For recorded display, add `--exposure NAME` to `ep results sql`. Keep unknown `[presented.NAME]` separate from false, regardless of the answer.
- For Humanize events use `ep results event-summary` with full downloads. For coverage, failures and denominators see `edsl:edsl-results-validation`.

`ep validate --file results.ep` checks deserialization and reports row count and question names.

## Analyze saved responses

- To grade answers with a key or sum recorded rubric points, use `edsl:edsl-results-scoring`.
- To compare categorical predictions with reference labels or measure agreement among raters, use `edsl:edsl-results-classification`.
- To rake survey weights, check held-out margins or calculate a weighted mean, use `edsl:edsl-results-weighting`.
