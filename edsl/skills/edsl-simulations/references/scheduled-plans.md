# Scheduled agents and rules

Use a scheduled plan when each round consists of a sequence of actor decisions and rule updates. For example, residents can decide whether to move before a city machine resolves their requests. Keep each decision on the machine that owns it. Use an [event calendar](discrete-events.md) when the next action depends on a simulated timestamp.

## Run a small parameter grid

Run in a fresh directory with the matching EDSL installation.

```bash
ep state plan --example opinions --grid '{"weight":[0,0.5,1]}' -o plan.json
ep state plan plan.json
ep state run-plan plan.json --backend python -o tables.json
```

Inspect the exit code, JSON `status` and `warnings` for each command. The saved plan contains the machines, schedule, parameters, stopping rule and recorded views. Other examples include `market`, `epidemic` and `schelling`.

```python
from pathlib import Path
from edsl.sharedstate import Simulation

plan = Simulation.from_json(Path("plan.json").read_text(encoding="utf-8"))
trials = plan.replicate(2).run().rows["runs"]
assert len(trials) == 6
for row in trials:
    print(row["param.weight"], row["seed"], row["stop_reason"], row["rejections"])
```

To compare simultaneous and sequential updates under the same treatment grid,
follow the [paired experiment](paired-experiments.md). Preserve the seed,
check stopping reasons and record round history for a synchronized replay.
The zero-weight cell above never converges because nobody moves.

## Adapt the design

- Put independent actor state in a `Population` and shared rules in a named `Machine`. Use `Each` for a population and `Call` for a singleton. Choose simultaneous updates when everyone should observe the same starting state. Sequential updates let later actors observe earlier actions.
- Use `Param` for experimental inputs. Set `max_rounds` and choose an `until` condition when the model can finish early. Record public views needed for analysis. Check whether a run reached the bound before convergence.
- For a frozen decision rule, import `Dense` and `NeuralNetwork` from `edsl.sharedstate`. Check the policy numerically with `policy.forward(...)` and use `policy.predict(...)` inside a machine expression. For `NeuralNetwork.from_sklearn(model, inputs=[...])` or `from_torch`, verify feature order, preprocessing, output labels and scores. The coefficients travel with the plan.
- A live `Ask` step needs the Python EDSL host even with the Rust scheduler. Replay saved answers for offline checks. The Rust skill covers standalone builds for plans without live decisions.
