# Fixed points and unilateral deviations

Use `Equilibrium` around a standalone `Simulation` when a parameter should agree with a model prediction or when actors can change policies. The plan owns all behavioral rules. The solver uses numeric parameters and recorded final observations. Use the Rust toolchain for execution.

```python
from edsl.examples.shared_state.equilibrium import inventory
from edsl.sharedstate import BestResponse, Equilibrium, FixedPoint, Regret

# The shop's demand depends on the shortfall customers expect.
study = Equilibrium(
    inventory().simulation,
    updates=(FixedPoint("forecast", "demand", rate=0.75),),
    strategies=(BestResponse("seller", "profit", {"stock": [4., 6., 8., 10.]}),),
    convergence=Regret(residual_tolerance=1e-5, tolerance=1e-6),
    report=("demand",),
).grid(potential=[6., 8., 10.])
fit = Equilibrium.from_json(study.to_json()).solve()
assert all(row["converged"] for row in fit.rows["solutions"])
assert fit.fitted(1).parameters["stock"] == 8.
```

- Use a float or a nonempty float vector as the initial parameter for `FixedPoint`. Record a scalar or matching vector. Each update moves the current value a fraction `rate` toward the sample mean. Check the maximum absolute difference before damping.
- Use `EmpiricalCDF("cdf", "outcome", points=81, step=0.0625, group="group", integral="areas")` for conditional distributions. Initialize one nondecreasing row of probabilities per group in a flat float vector. The optional integral has the same length. Group labels start at zero. Every group needs observations. The knots measure the fraction strictly below each threshold.
- A role controls the Cartesian product of its choices. Include the starting value and match its numeric type. For individual agents in a population, set `member=i` and record a payoff vector. Only element i of each controlled vector changes. Ensure that other agents cannot read a private deviation as a change to their own policy.
- Put exogenous parameters on `.grid()` and specify numeric defaults. Use `.replicate(n)` on the simulation to set the size of each seed batch. Keep seed-based draws keyed to persistent identities across deviations.
- Inspect `fit.solutions`, `fit.iterations` and `fit.responses` as EDSL datasets. Each solution's `report` maps requested columns to held-out values in replicate order. A missing regret means no strategy search was performed. The gain standard error uses paired differences and is undefined for one replicate.
- Inspect the status before reusing a profile. A cycle, exceeded budget or failed validation leaves the last evaluated profile available via `fit.fitted(cell)`. Convergence only covers the specified policy sets, tolerance and simulated samples. Deterministic models repeat the same calculation in validation.
- The default solver requires typed Rust execution. Use `solve(optimize=False)` for the general Rust scheduler. External model calls via `Ask` are excluded.

For congestion see `edsl.examples.shared_state.equilibrium.routes`. For differentiated products run `python -m edsl.examples.shared_state.product_market`. For the job search example in the repository run `python -m examples.job_search_equilibrium.general`.
