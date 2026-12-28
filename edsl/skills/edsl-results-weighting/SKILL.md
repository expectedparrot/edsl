---
name: edsl-results-weighting
description: Calibrate survey weights to population margins with raking. Use for calibration and weighting of EDSL Results or CSV respondents, cap diagnostics, held-out margins, Kish effective sample size and weighted means.
metadata:
  tags: [edsl, results, calibration, weighting, raking, survey-weights]
---

# Calibrate and check survey weights

For existing weights, go directly to `ep results weights` to check dispersion or estimate a weighted mean. Use `ep results rate` for a weighted percentage.

## Rake survey weights

Prepare one respondent row per ID, with the base weight and a categorical column for each target margin. Create joint categories explicitly. Document missing-value assignments and any pooling of sparse groups, and aggregate their target shares consistently.

For example, use this `margins.csv` when the target population is 40% North and 60% South.

```csv
variable,category,target_share
agent.region,North,0.4
agent.region,South,0.6
```

```bash
ep results rake responses.ep --targets margins.csv --holdout checks.csv --id-field agent.name --cap 4 -o weighted.ep
ep results weights weighted.ep --weight metadata.bounded_weight --column answer.amount
ep results rate weighted.ep --column answer.approved --value Yes --weight metadata.bounded_weight
ep results rake respondents.csv --targets targets.csv --id-field respondent_id --base-weight base_weight --cap 4 -o candidates.csv
```

Use qualified variables such as `agent.region` with Results and plain CSV headers with CSV input. Both target files use `variable,category,target_share` columns with positive shares summing to one per variable. Holdout variables are checked after fitting. Inspect `data.holdout` for remaining errors in percentage points. A new weighted Results file stores `metadata.bounded_weight` and `metadata.unbounded_weight`. The optional mean from `weights` excludes missing outcomes and reports its own weight sum and effective sample size.

Python targets use the original category values. Numeric `1` and `1.0` match each other. Text `"1"` and boolean `True` each form a separate group. For saved Results, the CLI reads target and holdout CSV categories using the observed type of each variable. For a mixed variable, add a `category_type` column and specify `text`, `number` or `boolean` (true/false) on each of its rows. For example, these two targets allocate different shares to numeric and text answers.

```csv
variable,category,target_share,category_type
answer.code,1,0.25,number
answer.code,1,0.75,text
```

With CSV respondents, category matching is always textual, so `01` and `1` stay distinct.

Compare the bounded and unbounded fit. Report maximum weight relative to the mean, Kish design effect, effective sample size and the largest target miss before and after bounding. Explain how the cap trades target fit against weight dispersion. The output CSV includes both weight columns.

Use the cap and benchmarks supplied for the study. Omit `--holdout` when there are no independent checks. Omit `--base-weight` to start from equal weights. Raking requires positive starting weights. The weighted summaries accept zeros if total weight is positive.

## Interpret the checks

If half of respondents are from each region in this example, equal starting weights should give 0.8 for each North respondent and 1.2 for each South respondent. Both weight vectors have mean one. A cap of one forces equal weights, leaving North 10 percentage points above target. Read `warnings`, `data.bounded_method`, `data.cap_conflicts` and `data.margins` before using a trimmed result.

A failed unbounded fit needs investigation of category support and joint feasibility. Never add fictitious respondents. A held-out category with zero observations remains visible in `data.holdout`. Good fit to a calibration margin alone does not establish representativeness.

In Python, pass records with the same three target fields to `weighted, report = results.rake(targets, id_field="agent.name", cap=4)`. Use `weighted.weight_summary("metadata.bounded_weight", column="answer.amount")` to check the observed outcome base.
