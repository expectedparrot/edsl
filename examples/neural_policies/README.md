# Who wanted to move?

An EDSL simulation can use an estimated decision rule and still enforce explicit institutional rules. Here residents decide whether to ask for a move. The lottery allocates vacancies. **Which variable should we train the resident to predict?**

[Explore the 15 saved runs](report.html) by lottery seed and score cutoff. You can also inspect a decision for any of the 45 possible neighborhood counts.

This experiment is entirely synthetic. We know the true preference rule, so we can check both individual decisions and the resulting distribution of households.

## Run a frozen policy

Run from the root of this checkout. The two fitted [request](requested.policy.json) and [move](moved.policy.json) policies are included. Running them requires no training libraries. Choose `backend="rust"` for a native run with Cargo.

```python
from pathlib import Path
from edsl.sharedstate import NeuralNetwork, Simulation, Views
from edsl.examples.shared_state.schelling import schelling

folder = Path("examples/neural_policies")
model = NeuralNetwork.from_json((folder / "requested.policy.json").read_text())
print(model.inputs, model.layers)
print(model.forward(same=3, occupied=8))  # A0032 in round 1, about 0.995

plan = schelling(side=8, vacancies=6, seed=42, policy=model)
design = plan.grid(cutoff=[0.25, 0.50])
restored = Simulation.from_json(design.to_json())
results = restored.run(backend="python")
for row in results.rows["runs"]:
    print(row["param.cutoff"], row["round"], row["similarity"], row["stop_reason"])

# Record aligned arrays in resident order. The ordinary board uses site order.
audit = plan.run(max_rounds=1, record={
    "id": Views("residents", "id"),
    "score": Views("residents", "score"),
    "request": Views("residents", "move"),
})
panel = audit.members("id", "score", "request")
```

## How the label changes the city

We simulated the first round of sixteen 10 × 10 cities with two equally sized groups and ten vacancies. Each resident asks to leave if fewer than 40% of occupied neighbors belong to their group. Of 1,080 training observations from twelve cities, 318 residents asked to leave and 120 got to move. Never treat a missed lottery draw as evidence that someone wanted to stay.

We fit two scikit-learn classifiers, each with the same two features, four hidden tanh units and a sigmoid output. One learned from requests. The other learned from completed relocations. We split by city before fitting. Four new cities provided 360 held-out decisions. The exported networks reproduced the original fitted scores to within numerical tolerance.

At a cutoff of 0.50 the request model recovered all 360 held-out decisions. The move model recovered 252, exactly the accuracy of predicting everyone stays. Across all 45 possible pairs of counts, its largest score was about 0.4545. **Even the neighborhood it rated most likely to generate a move fell below the cutoff.**

To examine the consequences, we placed each policy into the same 50 × 50 city and reran the lottery with seeds 42, 43 and 44. Here are the seed 42 outcomes.

| Resident policy | Score cutoff | Initial requests | Rounds | Same-group pairs at the end |
| --- | ---: | ---: | ---: | ---: |
| Original rule | — | 686 | 18 | 84.47% |
| Trained on requests | 0.50 | 686 | 18 | 84.47% |
| Trained on moves | 0.50 | 0 | 0 | 49.65% |
| Trained on moves | 0.25 | 657 | 13 | 78.16% |

The request model recovered all 45 decisions at both tested cutoffs. For each lottery seed, every address matched the original rule in every round. This is a check against a known data-generating process. Only three lottery seeds and one deployment layout were used. The fitted models and the illustrative decision cutoffs carry no claim about real residents.

**Why might this matter elsewhere?** A hire depends on an application and an employer’s decision. A completed trade depends on an order and a counterparty. Before fitting an actor’s policy, separate its choice from the institutional process that permits the choice to take effect.

## Reproduce the study

Use an environment with this EDSL checkout, NumPy, scikit-learn and Cargo. Supply a new directory. The Python backend also works and is slower on the full board. For a small check, add `--backend python --side 10 --repetitions 1`.

```bash
python -m examples.neural_policies.study my-study
```

Open `my-study/report.html` locally. It runs offline. The directory also contains the following analysis inputs.

| File | Observation |
| --- | --- |
| `train.csv` and `test.csv` | One initial decision per person, keyed by layout seed and ID. Test rows include both predicted scores. |
| `*.policy.json` | A frozen policy with ordered feature names, activations, weights and biases. |
| `*.plan.json` | An experiment with the starting layout, schedule, seed, repetitions and rule or policy. |
| `*.results.json` | Raw run and round tables including the boards. Event tracing is disabled. |
| `trials.csv` | One final outcome per policy, cutoff and lottery seed, including the stop reason. |

Training uses seeds 10–21. Test layouts use 22–25. A separate seed of 42 fixes the deployment layout. Pair policies by lottery seed when comparing outcomes. Float precision and optimizer versions can change a refit. Use the supplied policies for exact coefficients. The [study script](study.py) includes the estimator settings and an independent comparison with `predict_proba`.

## Embed a network in another machine

`forward` scores numeric inputs immediately. `predict` returns an EDSL expression that runs when the machine receives its inputs. Bind by name to prevent feature order mistakes. Here is a deliberately simple, hand-set offer acceptance rule.

```python
from edsl.sharedstate import (
    Command, Dense, Machine, NeuralNetwork, StateType as T, arg, assign, field, state_field,
)

# The hidden units measure surplus and shortfall. Coefficients are illustrative.
acceptance = NeuralNetwork(
    inputs=["offer", "reservation"],
    layers=[Dense(2, "relu"), Dense(1, "sigmoid")],
    weights=[
        {"weights": [[1, -1], [-1, 1]], "bias": [0, 0]},
        {"weights": [[0.5, -1]], "bias": [0]},
    ],
)
worker = Machine(
    name="Worker",
    constants={},
    fields={"reservation": state_field(T.number(), 20), "score": state_field(T.number(), 0.0)},
    commands={"consider": Command({"wage": T.number()}, (
        assign("score", acceptance.predict(reservation=field("reservation"), offer=arg("wage"))),
    ))},
    view={"accept": field("score") > 0.5, "score": field("score")},
)
worker.validate()
with worker.session() as session:
    session.execute("consider", {"wage": 22})
    assert session.render_view()["accept"] is True
```

In a full labor market simulation, the firm or matcher would act on the worker’s public answer. An experimental design can vary the offer distribution separately from worker preferences.

## Bring your own weights

- **scikit-learn** — `NeuralNetwork.from_sklearn(fitted_mlp, inputs=["same", "occupied"])` transposes fitted matrices into output-row order. For a binary classifier the scalar corresponds to `classes_[1]`. Retain the class order with the study.
- **PyTorch** — `NeuralNetwork.from_torch(sequential, inputs=["same", "occupied"])` snapshots standard `nn.Linear` layers and optional ReLU, Sigmoid, Tanh or output-axis Softmax activations. Use a plain `nn.Sequential` with no hooks or custom forward behavior. Compare the original model in evaluation mode with the exported scores.
- **JSON** — supply a path in `weights=` to load a list of records in the format used in the worker example. Each matrix is shaped `[outputs][inputs]`. To reload a complete exported network, use `NeuralNetwork.from_json`. A serialized machine embeds the coefficients. File references are resolved only during explicit authoring.
- **Multiple outputs** — one unit yields a scalar. Wider layers return a sequence, so you can read a particular action score with `.at(i)`. Use `linear` for uncapped values, `sigmoid` for binary scores or `softmax` for mutually exclusive options. A score is deterministic. Model a choice draw separately if the research design calls for randomness.
- **Feature scaling** — preserve the training transformations in your input expressions. Neither exporter imports external preprocessing. Check near-cutoff observations in Python and Rust. Both use 64-bit arithmetic and small numerical differences can change a decision.
- **Schelling** — allowed input names are `same`, `occupied`, `same_share` (zero when isolated), `threshold` and `previous_moves`. The last counts completed moves through the current address. The offered models use only the first two features. A grid over `cutoff` changes how the resident acts on its score. Varying `threshold` only matters to a policy that reads it.
- **Scope** — this is inference for small, frozen dense networks. Training stays outside the simulation. The ordinary machine size and execution limits apply, and anyone with the plan can inspect the embedded weights.
