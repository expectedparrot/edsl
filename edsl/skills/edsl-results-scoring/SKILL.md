---
name: edsl-results-scoring
description: Grade an exam or quiz and score saved EDSL Results with an answer key. Use for grading and scoring, checkbox partial credit, item weights, rubric scores and regrading without inference.
metadata:
  tags: [edsl, results, grading, scoring, answer-key, rubric]
---

# Grade saved answers

Inspect question names and saved values with `ep surveys questions responses.ep` and `ep results select --file responses.ep --column 'answer.*' --limit 3`. Use the supplied key and grading policy. Keep the key separate from respondent-facing files. Scoring reads saved answers locally. It can match text exactly or use recorded ratings. It makes no model calls.

If the researcher wants a comparison against a different reference label per observation, use `edsl:edsl-results-classification`.

## Grade from a separate key

Each entry in `key.json` names a question. Use the actual saved answer type. The following key has 13 possible points.

```json
{
  "capital": "Lima",
  "spelling": ["colour", "color"],
  "sum": {"correct": 4, "points": 2},
  "primes": {"checkbox": [2, 3, 5], "points": 3, "partial_credit": true},
  "clarity": {"rubric": {"poor": 0, "fair": 1, "good": 2}},
  "reviewer_points": {"out_of": 4}
}
```

```bash
ep results score responses.ep --key key.json --id-field agent.name --limit 5 -o items.csv
ep results score responses.ep --key key.json -o graded.ep
ep results select --file graded.ep --column metadata.score --column metadata.score_fraction --limit 5
```

- A scalar requires exact equality. A JSON list accepts any one value. To weight alternatives use `{"any_of":["colour","color"],"points":2}`. Booleans and numbers are distinct.
- A checkbox set requires an exact match in any order by default. With partial credit, subtract extra selections from correct selections, floor at zero, divide by the number of required choices and multiply by item points. An empty selection earns zero.
- A rubric maps recorded text ratings to points. The maximum defines the possible points. Use `out_of` for numeric scores already awarded. Unknown ratings and out-of-range points fail validation.
- Absent, null and blank responses earn zero and are counted as missing. All keyed items contribute to the denominator, including skips. Use separate keys for different forms. Unkeyed answers are ignored.
- The JSON preview limits rows. The CSV contains every keyed item per row. A new Results package retains all original answers and adds `metadata.score`, `metadata.score_possible`, `metadata.score_fraction` and `metadata.score_items`. Keep the package private. Regrade the original with a revised key.

## Check the grade report

Check `data.possible` against the intended maximum. Inspect `data.item_counts` and verify the four statuses sum to `data.row_count` for each item. If an item has many missing answers, check survey routing and exposure with `edsl:edsl-results-validation` before interpreting low scores. The report never determines why a response is missing.

For a concrete check, selecting 2 and 5 on the primes item earns two points. Adding 4 reduces that to one. A blank response earns zero and remains distinguishable from a wrong response. Compare regrades by a stable identifier when combining exports. The row index is local to each input.

For Python, `results.score(key)` returns the full report and `graded, report = results.with_scores(key)` also creates a scored copy.
