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
