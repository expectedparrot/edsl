# Response diagnostics and psychometrics

Analyze a single homogeneous source per command. Save the JSON envelopes alongside the study. Inspect status and warnings. Use the actual declared type, one of `human`, `benchmark`, `simulated-cognitive` or `simulated-behavioral`. A declaration is supplied by the researcher. Verify origin independently. Check provenance before analysis, including rendered options and sample membership.

```bash
ep results diagnostics human.ep --against survey.ep --source-type human
ep results diagnostics pilot.ep --against survey.ep --source-type simulated-behavioral --question trust
ep results outcomes human.ep --question trust
ep results rate human.ep --column answer.trust --all-options --among-offered
```

Each report includes the input file hash and stored survey digest when available. Use `--against` to reject a mismatched instrument. Flat CSV uses exact headers and has no embedded survey. Omit `--against` for CSV and document the external link to a revision.

Missing rate counts all blank rows including planned skips. Separate non-exposure, failures and unknowns before inferring item nonresponse. Entropy in bits summarizes the distribution of whole observed answers. Inspect fixed option counts, floor and ceiling rates, bounds and variation. Use recorded menus for randomized displays. Recorded item times cover only usable start and answer pairs and can include idle time. Compare sources side by side using common items, denominators and scoring. Report differences in means, missing rates and distributions only when wording, population and mode support the comparison.

## Scale reliability

Define a scale before inspecting outcomes. For example, save as trust.json.

```json
{"scale_id":"trust","items":["trust","rely","doubt"],"reverse_scored":["doubt"],"range":[1,5]}
```

```bash
ep results scale human.ep --definition trust.json --source-type human --against survey.ep
```

Items must be distinct, numeric and scored on compatible scales. Supply increasing endpoints for reverse scoring (low + high − answer). Verify any recoding from labels, direction randomization and special missing codes before scoring. Check excluded rows and sample composition. The command uses complete cases throughout, raw Cronbach alpha, corrected item–rest correlations and alpha if deleted. Matrices and loadings follow item order. With NumPy available it reports Pearson correlation eigenvalues and estimates standardized McDonald omega from a one-factor principal-axis model when estimable. Inspect the fit assumptions, signs, small-sample warnings and any unavailable status. Treat these results as exploratory. Never drop an item solely to increase reliability.

For a prespecified criterion append e.g. `--min-n 100 --min-alpha 0.8`. An unmet or undefined criterion exits 5 with the report in `error.details`. Thresholds apply only to this file and scale. Count independent people separately when rows repeat. Internal consistency alone cannot establish construct validity or suitability for a decision.
