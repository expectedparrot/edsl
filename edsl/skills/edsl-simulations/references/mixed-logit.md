# Mixed logit for repeated choices

An employer may consistently favor specialists, even when two employers
face identical prices. `MixedLogit` draws a coefficient vector for each actor
in a trial. Each decision gets its own logit draw conditional on that vector.

### Inspect individual and population preferences

```python
from edsl.sharedstate import MixedLogit, ChoiceModel, Process, Simulation

model = MixedLogit(
    means={"hire": 0.5, "price_premium": -0.8, "specialist": 0.25},
    stddevs={"specialist": 1.5},
    outside_option={"id": "no_hire", "utility": 0.0},
)
pool = [
    {"id": "generalist", "hire": 1, "price_premium": 0, "specialist": 0},
    {"id": "specialist", "hire": 1, "price_premium": 0, "specialist": 1},
]
firm = model.for_actor("employers:0", seed=0)
print(firm.coefficients)
print(firm.probabilities(pool))    # this employer
print(model.probabilities(pool))   # population average, requires NumPy
```

The specialist coefficient varies normally across employers. The other
coefficients stay fixed. Each unit of `price_premium` represents 10 dollars per
hour above a baseline of 30 dollars. These standard deviations describe differences between
people. They are separate from uncertainty in the estimated means. A normal
coefficient can take either sign, so leave price fixed if every employer
should prefer a lower price with other attributes held equal.

### Estimate from repeated decisions

```python
from edsl.examples.shared_state.mixed_hiring import FEATURES, OUTSIDE, history

menus, winners, firms = history()  # 500 synthetic firms, 8 choices each
fitted = MixedLogit.fit(
    menus, winners,
    actor_ids=firms,
    features=FEATURES,
    random_features=["specialist"],
    outside_option=OUTSIDE,
    order=25,
)
policy = ChoiceModel.from_json(fitted.to_json())
print(policy.means, policy.stddevs)
```

Supply one observed choice, one set of considered alternatives and one
stable actor ID per decision. Observations may be interleaved. For each
actor, the fitter multiplies the conditional probabilities of their decisions
before averaging over possible tastes. Assigning fresh IDs to repeated
decisions loses the information about persistence. Use
`policy.log_likelihood(menus, winners, actor_ids=firms, order=25)` to score
a panel. For predictive evaluation, hold out whole employers.

Fitting uses NumPy and SciPy. Population probabilities and panel likelihoods
use NumPy. The fitted simulation itself needs neither library for choice
evaluation. This implementation supports independent normal coefficients.
It uses Gauss-Hermite quadrature with `order` points per random coefficient,
from 2 to 100 per dimension and up to 4,096 combinations. Check sensitivity
by refitting at a higher order. Optimizer convergence alone cannot establish
that the data identify the spreads.

### Run two decisions per employer

```python
employer = (
    Process("employer")
    .choose("applications", model=policy, save_as="first")
    .wait(30)
    .choose("applications", model=policy, save_as="second")
    .finish()
)
plan = Simulation(
    processes={"employers": employer},
    population=[{"applications": pool}],
).replicate(5000)
rows = plan.run(backend="rust", optimize=True).rows["runs"]
same = sum(r["first"][0]["choice"] == r["second"][0]["choice"] for r in rows)
print(same / len(rows))
```

A process identifies each actor by group and row, such as `employers:0`.
Keep group names and population order stable across scenarios. The trial
seed and actor ID determine tastes. The step name distinguishes decisions.
For a changing menu inside a machine command, use
`policy.choose(field("applications"), actor=field("employer_id"))`.
A scheduled command supplies its seed and decision key. Pass distinct
`key` values for multiple choices within the same command. To reproduce a
single numeric decision use `policy.sample(pool, actor="employers:0", seed=0,
key="choose.employers.first:0")`.

Run `python -m edsl.examples.shared_state.mixed_hiring` with NumPy, SciPy
and Cargo to save the model, plan and summary under `artifacts/mixed_hiring/`.
The report compares the simulated repeat rate to the joint model prediction
and to independent decisions with identical marginal shares. All three
count choosing no hire twice as a repeat.
