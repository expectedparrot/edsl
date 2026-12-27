# Estimating parameters with GMM and simulated moments

Use `GMM` when a simulation should reproduce observed statistics or satisfy instrumental variable restrictions. Both a standalone `Simulation` and an `Equilibrium` can supply the observations. Python builds the specification. A single Rust executable runs the simulation, updates parameters, and computes diagnostics.

## Fit two simulated moments

```python
from edsl.examples.shared_state.moment_estimation import service_times
from edsl.sharedstate import GMM, Moment

# A service takes setup + width * U, with U uniform on [0, 1).
plan = service_times().simulation
study = GMM(
    plan,
    bounds={"setup": (0., 4.), "width": (0.1, 6.)},
    moments=(Moment("time", 3.5), Moment("square", 13.)),
)
fit = GMM.from_json(study.to_json()).fit()
assert fit.rows["converged"]
print(fit.estimates, fit.rows["validation_objective"])
reusable_plan = fit.fitted()
```

The targets above are the mean and **raw second moment** of duration. To match a variance, add the square of the observed mean to the variance first. Other statistics can be calculated by the machines and exposed through final recorded views.

## Specify a moment

Each observation contributes `(output - target) * instrument`. The target defaults to zero and the instrument to one. The optimizer minimizes the weighted quadratic form of the mean contributions. The objective has no sample-size multiplier.

- A scalar output gives one observation per repetition. A vector gives one per element. All columns need the same observation count and ordering. For a single component use `Moment("shares", 0.24, index=1)`. To fit several shares individually, use one indexed moment for each.
- A vector target pairs observations within each repetition. Without an index, one vector moment averages those paired errors. To use instruments, record the instrument in the simulation and specify its name. A scalar instrument multiplies every element. A vector instrument follows the output's indexing.
- For nested equilibrium, keep estimated parameters separate from the controls the inner solver updates. A failed inner solve stops estimation. Use tighter tolerances for the inner solver than the changes you need to detect.
- Supply float starting values in the simulation's parameters, one finite bound pair per unknown, and at least as many moments as unknowns. Use one design per fit. To compare environments, include a population of observations or construct one study per environment.
- Use identity weights by default or supply a symmetric positive definite matrix with `weights=`. Set `two_step=True` to refit with the inverse centered covariance of first-stage contributions. Check redundant instruments before using `ridge=` to add a positive diagonal adjustment.

## Interpret a fit

Inspect `fit.rows["status"]`, `fit.rows["boundary"]`, `fit.iterations`, `fit.moments` and `fit.rows["stages"]`. A small objective can accompany a rank-deficient Jacobian. Try several starting values for nonlinear models. The solver is local. Convergence indicates a small search step or zero criterion. Instrument validity and global identification need separate justification.

`standard_errors` uses the heteroskedasticity-robust sandwich for independent observation rows and smooth moments. Treat observations from one interacting market as dependent and aggregate to one contribution per independent market before estimating. The estimator has no cluster adjustment. Fixed targets are treated as known. For a stochastic model matched to population targets, these errors measure simulation variability. With too few rows, a boundary estimate, rank failure or exhausted iteration budget, standard errors are omitted.

The same seeds apply to each training proposal. The next equally sized batch is used for validation. A deterministic plan repeats the same calculation. Use separate empirical records for an out-of-sample check.

Run `python -m edsl.examples.shared_state.moment_estimation` in the checkout for two-step demand estimation, a merger simulation using fitted preferences, and a service-time fit. See `artifacts/equilibrium/estimation/` for JSON problems, results and synthetic observations.
