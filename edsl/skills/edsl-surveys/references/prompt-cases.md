# Checking rendered prompts across respondents

Give each respondent a name and a list of checks. In each check, use literal text that uniquely identifies a sample answer or scenario value. The same text in an answer option could otherwise pass a memory check.

```json
{
  "cases": [{
    "name": "morning visit",
    "answers": {"badge": "K-381", "first_note": "floral aroma"},
    "scenario": {"site": "North Hall"},
    "traits": {"role": "visitor"},
    "checks": [
      {"question": "first_note", "scope": "user", "expect_text": ["North Hall"], "forbid_text": ["K-381"]},
      {"question": "comparison", "expect_text": ["floral aroma"], "forbid_text": ["K-381"]}
    ]
  }]
}
```

```bash
ep surveys check-prompts tasting.ep --cases respondents.json --output report.csv
```

Put earlier answers in `answers`, keyed by the survey question names. For example, a source column called `first_impression` can supply the answer for a question called `opening`. Each check lists `unprovided_prior_answers` when its memory or templates reference an earlier question whose value was omitted. Conditional wording and skipped questions can make omissions intentional.

The checker renders the named questions in the saved survey with the sample context. It supplies only answers from preceding questions in the saved order. By default each required literal can appear in either prompt, and forbidden literals must be absent from both. Set `scope` to `user` or `system` to test one prompt. A failed run exits with code 5, includes every verdict in `error.details`, and still writes the CSV. Use `ep surveys preview-prompt` to inspect one full rendering. Use `check-paths` to verify which questions a respondent reaches.

## Rerunning from a table

When samples come from a CSV, JSON array or ScenarioList package, use `--rows` to run the same checks for every row. Save the following as `template.json`.

```json
{"cases":[{
  "name":{"$field":"visit_id"},
  "scenario":{"site":{"$field":"branch"}},
  "answers":{"first_note":{"$field":"first impression"}},
  "checks":[{"question":"comparison","expect_text":[{"$field":"first impression"}]}]
}]}
```

```bash
ep surveys check-prompts survey.ep --rows visits.csv --cases template.json --output report.csv
```

To write a joinable CSV directly, add `--column case=visit_id --column question --column result`. The `result` field contains `pass` or `fail`. Optional `missing_text` and `forbidden_text_found` fields record the literals behind a failure.

Column names match exactly, including spaces. CSV values retain their spelling, including leading zeros. JSON or ScenarioList fields can carry typed scenario values or structured answers such as a checkbox list. Use text columns for case names and literal text assertions. Rerunning reads the current file and replaces the report after the cases have been validated.
