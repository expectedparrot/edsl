# Results queries and handoffs

## SQL inputs

```bash
ep results sql receipts.ep --as receipts --table drivers panel.ep --table depots depots.ep --describe
ep results sql receipts.ep --as receipts --table drivers panel.ep --table depots depots.ep --query-file reminders.sql -o reminders.csv
```

The positional table defaults to `self`. Use `--as` to match a supplied query. Quote dotted names as single identifiers, e.g. `self.[scenario.site]`. AgentList tables expose `name` and `[traits.FIELD]`. ScenarioList tables expose the stored fields. CSV identifiers stay text. For missing responses start from the roster and left join receipts. Order by the roster's `rowid` to retain source order.

For paired model comparisons use `ep results sql --pair` with the answer field and repeated `--on` fields for participant, scenario, iteration and any subgroup keys. `--levels LEFT RIGHT` sets model order. `--across` selects another text field. Query `pairs` for disagreements. Inspect duplicate keys, absent records and recorded omissions separately.

## Humanize events

`ep results event-summary responses.ep --events events.jsonl --question route --event map_open -o opens.csv` reports observed, eligible and inconclusive responses. Pass full event downloads, repeat `--events` for overlapping files and use `--filter` for cohort eligibility.

For custom joins, add `--table events events.jsonl`. Join `json_extract(events.record, '$.response_uuid')` to `[agent.response_uuid]`. Count distinct event IDs across downloads. For item exposure add `--exposure remark` and use `AVG([has_answer.remark]) FILTER (WHERE [presented.remark]=1)`. A zero and a NULL presentation flag have different meanings.

## Export

```bash
ep results export visits.ep --long --question-type free_text --answered-only --field scenario.ticket ticket --field question_name question --field answer response -o coding.csv
ep results export signed.ep --ref COMMIT --field answer.rating Rating --output signed.csv
```

Long exports use each interview's recorded question type when available. Follow the recorded-prompt command in `ep inspect results.ep --ref COMMIT` for the prompt shown on that revision.

Lists and dictionaries export as JSON within CSV cells. An empty list differs from a blank cell. JSON array indexes start at zero. The relational `rankings` and `selections` views count from one. For nested tables and joins see `edsl:edsl-results-database`. Matrix objects use the values in `question_items` as keys, even when `item_labels` shows different wording. To retain selected-but-unrated items, expand selections and left join ratings within each response.

For rates and costs, repeat `--report-column FIELD HEADING` to choose columns and labels. Use `--count-by HEADER` with the final output name for counts of exported rows. With SQL exports, `--preview-rows 5` returns `data.preview.rows` and `truncated` alongside the full CSV. To treat ASCII whitespace-only replies as empty in SQLite use `trim([answer.comment], char(9,10,11,12,13,32))`.
