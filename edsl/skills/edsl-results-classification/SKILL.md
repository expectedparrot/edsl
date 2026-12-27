---
name: edsl-results-classification
description: Measure classification accuracy against reference labels or inter-rater agreement in saved EDSL Results. Use for confusion matrices, precision, recall, F1, Cohen’s kappa and Fleiss’ kappa.
metadata:
  tags: [edsl, results, classification, agreement, metrics, kappa]
---

# Compare categorical labels

Use classification when one source defines the correct label. Use agreement for peer raters, including human reviewers or models. Both commands operate offline on single categorical values. Inspect `ep results columns --file ratings.ep` for qualified fields. Check that the sources use the same coding scheme. Text, booleans and numeric labels are distinct.

## Compare a prediction to a reference

```bash
ep results classification labeled.ep --reference scenario.truth --prediction answer.label
ep results classification predictions.ep --prediction answer.label --against reviewed.ep --reference answer.code --on scenario.item_id --on scenario.question_id
ep results classification weighted.ep --reference scenario.truth --prediction answer.label --weight metadata.bounded_weight
```

Within one file, both labels come from the same row. Across files, repeat `--on` to identify one observation per file. Use stored IDs and keep labels out of the key. Duplicates or missing keys fail validation. Review unmatched counts on each side. `n` counts complete pairs and `reference_coverage` divides that by all reference rows.

The confusion matrix lists observed reference/prediction cells. Precision, recall and F1 are per label. Undefined ratios are null and excluded separately from each average. Macro averages give equal weight to defined classes. Weighted averages use reference support. Micro scores equal accuracy for single-label classification. With `--weight`, `data.weighted` repeats the analysis using positive weight mass on complete pairs alongside ordinary counts.

## Compare peer raters

```bash
ep results agreement reviewed.ep --column answer.first --column answer.second
ep results agreement ratings.ep --rating answer.label --rater model.model --on scenario.item_id --on iteration.iteration
```

Choose one column per rater or one row per item and rater. Long data require a unique observation per item and rater. Check absent rows separately from blank labels. Each pair’s agreement and Cohen’s kappa use that pair’s available items. Observed panel agreement and Fleiss’ kappa use items rated by everyone. Kappa is null with no usable comparisons or when chance agreement is one.

## Check the comparison

For an item reviewed by three raters, two labels of A and one of B give one agreeing pair out of three. If the third rating is missing, the first two still contribute to their pairwise result. The item drops out of the panel statistic. Report the pair and panel counts alongside their coefficients.

For a reference comparison, check that `matched + unmatched_references` equals the reference row count and `n + incomplete_pairs` equals `matched`. A pair missing both labels counts once in `incomplete_pairs`. A missing prediction can reduce reference coverage while accuracy remains high. Use `ep results sql --help` for a row-level disagreement export. For an answer key shared by every row use `edsl:edsl-results-scoring`.

In Python, use `predictions.classification("answer.code", "answer.label", against=reviewed, on="scenario.item_id")` or `ratings.agreement(["answer.first", "answer.second"])`.
