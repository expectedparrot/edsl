---
name: edsl-results-inference
description: Analyze recorded inference costs, token usage, cache status, prompts, raw responses, retries and validation failures by model and question in saved EDSL Results using SQL.
---

# Trace inference in saved Results

For an overall price audit use `ep results cost results.ep --by-question` and `edsl:edsl-surveys-cost`. For joins to questions, models or interview details, query the full relational snapshot. Explicit `--column` selections omit the execution records.

```bash
ep results sql results.ep --relational --describe
ep results sql results.ep --relational --query "SELECT model, question_type, cache_status, COUNT(*) AS records, COUNT(cost_usd) AS priced, AVG(cost_usd) AS mean_recorded_usd FROM inference_calls GROUP BY 1, 2, 3"
```

Check `status`, `warnings` and query truncation. The schema includes a runnable `data.examples.inference_costs` query. Run the SQL below with `ep results sql results.ep --relational --query-file analysis.sql` or a Python session from `edsl:edsl-results-database`.

## Compare inference costs and token usage by model

`inference_calls` has one row per interview and question with inference evidence. A row may cover retries or a cache hit. Local answers with zero provider attempts and only zero-valued usage and cost fields stay in `responses`. Use `provider_calls_attempted` and `retry_count` where recorded. Missing evidence leaves gaps. Start from `interviews` or `responses` when you need a broader denominator.

```sql
SELECT result_set_id, model, question_type, cache_status,
       COUNT(*) AS records, COUNT(cost_usd) AS priced,
       SUM(cost_usd) AS recorded_usd, SUM(input_tokens) AS input_tokens,
       SUM(output_tokens) AS output_tokens, SUM(thinking_tokens) AS thinking_tokens
FROM inference_calls
GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4
```

Keep `fresh`, `cached` and `unknown` separate. A price on cached calls can represent the value of reused replies. Zero is a recorded price. NULL is missing and SQL aggregates skip it. Report coverage alongside sums. The view separates output and thinking tokens. Avoid adding a provider's completion total again. Confirm actual charges with the account ledger.

For a question-specific model override use `inference_calls.model_id`. Join `models` or `model_parameters` on that ID. Join `interviews._id` to `interview_id` for `agent_id` and `scenario_id`. Filter `agent_traits.trait`, `scenario_fields.field` and `model_parameters.parameter` to the keys of interest before summing costs to avoid multiplying records.

## Diagnose failures without exposing replies

A failed task can lack an answer. Inspect `exceptions` directly. This query checks for recorded prompts and replies while keeping their text out of the output.

```sql
SELECT e.result_set_id, e.source, e.question_name, e.stage, e.code, e.fixed,
       COUNT(*) AS events, COUNT(p.interview_id) AS with_prompt,
       COUNT(r.raw_response_json) AS with_reply, COUNT(v.validated) AS with_validation
FROM exceptions e
LEFT JOIN prompts p USING (interview_id, question_id)
LEFT JOIN raw_responses r USING (interview_id, question_id)
LEFT JOIN validations v USING (interview_id, question_id)
GROUP BY 1, 2, 3, 4, 5, 6 ORDER BY 1, 2, 3
```

Use both join keys. Task history may contain only failures, so its `history_index` cannot identify an interview. Those entries have NULL interview and question IDs. Keep sources separate because the same failure can appear in more than one source.

For rejected answers query `validations` with `validated = FALSE`. NULL means unknown. Check `task_status`, `answer_source` and `ep results outcomes results.ep --question NAME` for skips or missing evidence. When investigating a specific case, restrict prompts, raw replies and exception messages to the necessary rows. They can contain personal data.
