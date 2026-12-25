# Calibrating a simulation to observations

Call `Simulation.fit` or `Equilibrium.fit` to connect data to the compiled GMM
estimator. Both accept a CSV path, records, an EDSL Dataset, a ScenarioList or a
pandas DataFrame. Supply bounds for float parameters. The model supplies the
starting values and the predicted quantities.

## Match statistics from a sample

```python
from edsl.examples.shared_state.moment_estimation import service_times
from edsl.sharedstate import ObservedMoment

observations = [{"duration": x} for x in [2., 3.5, 3.5, 3.5, 3.5, 5.]]
fit = service_times().simulation.fit(
    data=observations,
    parameters={"setup": (0., 4.), "width": (0.1, 6.)},
    moments=[
        ObservedMoment("time", "duration"),
        ObservedMoment("square", "duration", statistic="second_moment"),
    ],
)
print(fit.estimates)
```

Without a population binding the estimator treats each observed statistic as
a fixed target and averages the scalar simulated output over repetitions.
Choose `mean`, `second_moment` or `variance` (divisor n). Only the observed side
gets this transformation. For instance, the simulation records squared
duration itself. Standard errors in this mode describe simulation uncertainty
conditional on the targets.

## Predict outcomes for individual people

The [AER TravelMode data](https://vincentarelbundock.github.io/Rdatasets/doc/AER/TravelMode.html)
cover 210 travelers choosing among four modes between Sydney and Melbourne.
The example downloads the public CSV once, verifies its checksum, and combines
the four alternatives into one record per person before splitting the sample.

```python
from edsl.examples.shared_state.travel_calibration import (
    estimate, travelers, MODES,
)

data = travelers("artifacts/calibration/TravelMode.csv")
fit = estimate(data)
print(fit.choice_scores(MODES))
fit.report("artifacts/calibration/choices.html", percentages=MODES, choices=MODES)
```

The example builds a reusable `CalibrationPlan` and calls its `fit` method with the following bindings.

- `population="people"` creates a population member for each training record.
  `inputs={"gcost": "gcost", "wait": "wait", "travel": "travel"}` maps each
  member attribute to a column. Use a sample member to declare the expected
  types. The fitter projects only the listed fields into members.
- `moments={"air": "air_chosen", ...}` pairs predicted probabilities with
  observed indicators in record order. Each pair contributes one mean error.
  Additional `checks` compare predictions with outcomes excluded from fitting.
  The car share is implied by the other three shares. In-vehicle time is a
  separate check on the choices the model predicts.
- `holdout=0.2, key="person", split_seed=42` reserves 42 travelers. A stable ID
  makes split membership independent of row order. Alternatively supply a
  second dataset as `holdout`. IDs must be unique across the two samples.
  The fitted parameters stay fixed when scoring held-out inputs.
- `group_by="party"` reports gaps for solo and group travel separately.
  A positive gap means overprediction. In this split the model overpredicts
  flying for group travelers and underpredicts it for solo travelers. These
  are descriptive comparisons on small samples.

Run `python -m edsl.examples.shared_state.travel_calibration` for the full
report. The choice score sums squared probability errors across alternatives
and averages across people. Its baseline uses the training shares for everyone.
Use `fit.summary`, `fit.residuals` and `fit.sensitivity` as EDSL datasets.
Sensitivity is a local derivative of the fitted moment, with the instrument
included when supplied. Check `fit.estimation.rows["status"]` before reusing
`fit.fitted()` or passing new input records to `fit.fitted(data)`.

The JSON returned by `fit.to_json()` includes training inputs, targets and
individual residuals. Keep it private when observations are sensitive.
`CalibrationResults.from_json(text)` restores the fit without rerunning it.
The HTML report includes aggregate results and subgroup labels. Review
small groups before sharing. For paired data with multiple simulation
repetitions, the report omits standard errors because labels are reused.


## Compare models on shared folds

Use cross-validation to compare specifications on development data. Keep an
independent sample for evaluating the selected model. Each `CalibrationPlan`
stores a simulation or equilibrium, bounds, inputs, moments and optional checks.
Use `plan.fit(data)` to refit it on new rows.

```python
from edsl.examples.shared_state.model_comparison import service_comparison, service_records
from edsl.sharedstate import CrossValidation

data = service_records()
design = service_comparison()
assignments = design.split(data)  # no compilation
result = CrossValidation.from_json(design.to_json()).run(data)
print(result.rows["scores"])
result.report("artifacts/calibration/comparison.html")
```

- Set `key` to a unique row ID and `block_by` to a repeated unit such as a
  person, firm or day. Check the split before running. A given seed and set
  of IDs and blocks produce the same assignments across input orders.
  Use `group_by` for subgroup diagnostics on individual predictions.
- Choose `score="late"` for RMSE on one output or `choices=("yes", "no")`
  for multiclass Brier scores on individual probabilities. Align the scored
  outputs, observed columns and statistics across candidates. Estimation
  moments may differ. Put a separate validation outcome in `checks`.
- Compare `result.scores` with each training fold’s baseline, then inspect
  `result.folds` for instability and estimates at bounds. Any failed fit
  stops the comparison. Rust may compile a new runner for each bound sample.
- Keep `result.to_json()` private if IDs or outcomes are sensitive. It includes
  assignments and held-out predictions. Restore with
  `CrossValidationResults.from_json(text)`. Review subgroup labels and cell
  sizes before sharing the HTML.
