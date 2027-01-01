---
name: edsl-results-database
description: Query nested answers such as QuestionList in EDSL Results with relational SQL, export a SQLite or DuckDB database, build a standalone interactive HTML explorer, reuse a Python session, or compare multiple surveys and waves in one database.
---

# Query relational Results

Use ordinary `ep results sql` on `self` for one row per interview. To query nested answers, question versions and joins, use `--relational`. Only the positional Results file expands. Additional `--table` inputs stay flat.

```bash
ep results sql results.ep --relational --describe
ep results sql results.ep --relational --query "SELECT result_set_id, question_id, question_name, option, COUNT(*) AS votes FROM rankings WHERE rank = 1 GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 5 DESC, 4"
```

Check `status` and `warnings`. Read `data.tables` for counts, columns, foreign keys and each child table's `example_query`. Read `data.views` for join keys and `data.examples` for runnable SQL. Keep the same column selection when querying. Check `data.truncated` or use `--query-file analysis.sql -o report.csv` for a full export.

## Choose the unit to count

- `interviews._id` identifies one interview. Join `responses` by `interview_id`, then `questions` by `question_id` for the recorded wording, type and menu. One name can have several versions. Check comparability before pooling.
- `responses.answer_json` covers every saved answer type. A missing answer key has no row. An explicit null has a row with SQL NULL. Check `presented` separately, since NULL means unknown exposure.
- `rankings`, `selections`, `allocations`, `matrix_responses` and `interview_turns` give one row per rank, selection, allocation, matrix entry or turn. Positions start at one. Count distinct interview IDs for interview counts. For response rates and eligible denominators see `edsl:edsl-results-validation`.

## Expand a QuestionList

For a list named `visits`, join `answer__visits._parent_id` to `interviews._id`. A nested list of tags joins to the visit's own `_id`. Use the actual table names from the schema. List indexes start at zero. Empty lists and nulls both have zero children, so inspect the parent's JSON to distinguish them.

```sql
SELECT i._id AS interview_id, v._index AS visit_index,
       v."value.city" AS city, t._index AS tag_index, t.value AS tag
FROM interviews i
JOIN answer__visits v ON v._parent_id = i._id
LEFT JOIN answer__visits__tags t ON t._parent_id = v._id
ORDER BY i._id, v._index, t._index
```

To count two independent lists such as visits and travel modes, aggregate each before joining. Joining both lists directly multiplies their rows.

```sql
SELECT i._id AS interview_id,
       (SELECT COUNT(*) FROM answer__visits v WHERE v._parent_id = i._id) AS visits,
       (SELECT COUNT(*) FROM answer__tags t WHERE t._parent_id = i._id) AS modes
FROM interviews i ORDER BY i._id
```

## Interactive HTML explorer

For a standalone offline Results explorer use `ep results export results.ep --column 'answer.*' -o survey.html`. Open the file directly. The page embeds SQLite and WebAssembly, so recipients can browse questions, filter by chart bars, inspect nested tables and run SQL. Use `results.to_explorer("survey.html", columns=["answer.*"])` in Python. A named `ResultsDatabase` also supports `to_explorer`.

Anyone with the file can download the complete embedded database. Restrict columns and interviews at export time and verify the receipt. The page's search, sorting and CSV download apply to the current preview of at most 2,000 rows. For complete large outputs, run the query with `ep results sql --relational` and an output file.

## Save or reuse a database

```bash
ep results export results.ep --column 'answer.*' -o answers.sqlite
ep results export results.ep -o study.duckdb
```

Export relational Results to a new SQLite or DuckDB file. SQLite is built in. DuckDB requires the optional `duckdb` package. Verify `data.tables.interviews` against the intended interview count and check child counts before sharing. Keep the source Results package for future exports.

A full export can contain sensitive traits, prompts, provider replies and exception text. Explicit `--column` selections keep those requested fields, nested values and selected answer metadata. They leave the separate agent, scenario, model and execution tables empty. Review selected free text and question metadata for sensitive content too.

To compare multiple surveys in one database, use named Results objects. See [Multiple surveys in Python](references/multiple-surveys.md) for reusable sessions and cross-survey joins. For model costs, token usage and failed calls, see `edsl:edsl-results-inference`.
