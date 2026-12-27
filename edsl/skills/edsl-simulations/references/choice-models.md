# Discrete choice models

An employer reviews applications after 48 hours. The process determines
when to decide. A `MultinomialLogit` gives each available applicant and the
option of hiring nobody a probability. Each decision samples one ID.
Fitting and simulation both run locally without an LLM.

### Fit or import preferences

Each observation contains all the alternatives the decision maker
considered and the ID of the one they chose. Use consistent feature units
and unique, nonempty text IDs within each set. Use `id_column="worker_id"`
for a different ID column. Supply the outside option once, separately
from the applicants. Its fixed utility anchors the utility scale's location.

```python
from edsl.sharedstate import ChoiceModel, MultinomialLogit, Process, Simulation
from edsl.examples.shared_state.hiring_choice import (
    FEATURES, OUTSIDE, applicant, synthetic_history,
)

# Synthetic data for illustration, with one to five applicants per employer.
pools, winners = synthetic_history(n=3000)
fitted = MultinomialLogit.fit(
    pools, winners, features=FEATURES, outside_option=OUTSIDE
)
policy = ChoiceModel.from_json(fitted.to_json())
print(policy.coefficients)
pool = [applicant("A", 20, 4.6), applicant("B", 30, 4.6)]
print(policy.probabilities(pool))
print(policy.sample(pool, seed=42))
```

Only fitting requires NumPy. To use coefficients from another estimator,
construct the model directly. Each utility is the dot product of the
record's features with the common coefficient vector. Here `hire` is one
for every applicant. Its coefficient is the intercept relative to no hire.

```python
from edsl.sharedstate import MultinomialLogit

imported = MultinomialLogit(
    coefficients={"hire": 2.0, "hourly_rate": -0.08, "rating_above_four": 1.25},
    outside_option={"id": "no_hire", "utility": 0.0},
)
assert imported.probabilities([]) == {"no_hire": 1.0}
```

The fitter maximizes the conditional log likelihood. Without an outside
option, features constant within every set cancel out. Check for redundant
features and separation if a fit fails. A positive `l2` adds a quadratic
penalty to the summed loss. Check predicted shares on held-out decisions
before using the model for counterfactuals. The model shares coefficients
across decisions and assumes that the odds between two alternatives stay
fixed when another option enters. For tastes that vary across people and persist over time, see [mixed logit](mixed-logit.md).

### Decide inside a process

Continue with the fitted policy and example pool above.

```python
employer = (
    Process("employer")
    .wait(48)
    .choose(alternatives="applications", model=policy, save_as="selected_worker")
    .finish()
)
plan = Simulation(
    processes={"employers": employer},
    population=[{"applications": pool}, {"applications": []}],
    until=72,
).replicate(10)

restored = Simulation.from_json(plan.to_json())
rows = restored.run().rows["runs"]
decisions = rows[0]["selected_worker"]
assert decisions[0]["time"] == 48
assert decisions[1]["choice"] == "no_hire"
```

Each population row supplies its own set at construction. The choice is
drawn when the actor reaches that step. An earlier timeout leaves no
choice entry. `save_as` names an event log containing `process`, `job`,
`time` and `choice`. Use a distinct name for each decision in a process.
To pair trials across scenarios, keep the process group, output name,
population order and alternative order stable.

For a changing set of applicants, use the expression
`policy.choose(field("applications"))` inside a machine command. For
example, `assign("worker", policy.choose(arg("available")))` stores the
selected ID in state for later decisions. Bind a sequence of records,
validate IDs and feature values at the input boundary with
`policy.prepare(records)`, and supply an outside option if the set can
be empty. By default a simulation supplies the trial seed and command key.
Use distinct keys for several draws inside one command. Outside a simulation,
supply an explicit seed and vary the key for repeated draws.

The plan contains numeric inputs, coefficients and ordinary machine
expressions. For trusted plans, run
`restored.run(backend="rust", optimize=True)`. To reproduce the three-price
experiment with 5,000 trials per price, run
`python -m edsl.examples.shared_state.hiring_choice` with NumPy and Cargo
installed. The fitted model, plans and summary go in `artifacts/hiring_choice/`.
