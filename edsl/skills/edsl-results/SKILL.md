---
name: edsl-results
description: Inspect, summarize, and export saved EDSL Results, including response counts, rating distributions, and feedback themes.
tags: [edsl, results, analysis]
---

# Read and summarize saved responses

Use saved Results files, not a run command's stdout. These operations are local
and need no model discovery, job execution, or cloud authentication.

```bash
ep results columns --file results.ep
ep results select --file results.ep --column answer.rating --column answer.comments
ep results export results.ep --column answer.rating --column answer.comments --output answers.csv
```

Choose real column names from `columns`; repeat `--column` for each selection.
`select` returns a JSON envelope unless `--csv` is explicitly requested. Inspect
its `data` and warnings. Use `--limit` for a preview; compute whole-file counts
and means from the full selection or export, not a limited sample. Local Python
or another analysis tool can calculate summaries after the CLI retrieves data.
Exclude missing ratings from a mean and report the denominator. Include zero
counts for unused scale points when reporting a complete rating distribution.

Check exported headers and row counts against the selected source. Keep only
requested columns, and check how qualified names appear in the export. Summarize
feedback from the actual comments. Preserve synthetic/test labels; do not treat
simulated responses as evidence about real people.

`ep validate --file results.ep` checks that the saved Results can be deserialized
and reports its row count and question names. This is not an audit of answer
completeness, response validity, or research conclusions. Use the specific
results command's `--help` for filters, ordering, or other output formats.

For study-level completeness, assignment checks, errors, or exposure denominators,
load `ep skills show edsl-results-validation --reference SKILL.md`. For a research
method beyond descriptive summaries, discover the relevant playbook with
`ep search "<research decision>"`.

For counts of human respondents who logged a particular browser event, use
`ep results event-summary --help` with the saved Results and full event downloads.
For a custom report joining saved Results to other Results, CSVs, or JSON Lines
event logs, use `ep results sql --help` to run a saved query over the source files.
