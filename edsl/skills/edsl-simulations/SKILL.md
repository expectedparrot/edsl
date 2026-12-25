---
name: edsl-simulations
description: Build and run EDSL process simulations, discrete-event queues and SimPy ports. Model arrivals, resource contention and service, fit discrete choice models including mixed logit for agent decisions, or schedule agent-based simulations. Use ep causal to design experiments incrementally. Generate structural causal models (SCMs) from social science hypotheses and estimate treatment effects. Build generative agents with memory, reflection and offline replay. Solve fixed points and equilibrium with best responses. Estimate simulation parameters with GMM, instrumental variables or simulated moments. Calibrate to empirical observations, diagnose holdout prediction errors and compare models with grouped cross-validation. Compare parameter grids and replicated trials in Python or compiled Rust.
---

# Process simulations in EDSL

Start with one actor's sequence of actions, the resources shared by actors and the stopping condition. Choose a common time unit. For a finite sequence, use `Process` from `edsl.sharedstate`. Each population record supplies one actor's inputs.

```python
from edsl.sharedstate import Process, Resource, Simulation

visitor = (
    Process("visitor")
    .wait_until("arrival")
    .request("desk", timeout=2)
    .on_timeout("leave")
    .wait(3)
    .release("desk")
    .finish()
)
plan = Simulation(
    processes={"visitors": visitor},
    population=[{"arrival": 0}, {"arrival": 0}],
    resources={"desk": Resource(capacity=1)},
    until=10,
)
design = plan.grid(desks=[1, 2])
rows = Simulation.from_json(design.to_json()).run().rows["runs"]
assert [len(row["completed"]) for row in rows] == [1, 2]
assert [len(row["abandoned"]) for row in rows] == [1, 0]
```

With one desk, the second visitor leaves at time 2 before the desk frees up at time 3. With two desks, both finish at time 3. The process builder generates a serializable machine and schedule. Keep decisions in the plan so the same rules can run in Python and Rust.

If `Process` is missing, check `ep info` and the path of `edsl.__file__` in Python. Use the interpreter and CLI from the same installation as this skill. In a source checkout, check the project's virtual environment.

## Choose the model

- For [processes and paired experiments](references/processes.md), use `wait_until` for absolute time and `wait` for elapsed time. A request timeout ends that actor's sequence. Pair each request with a release on the success path.
- For [custom discrete events](references/discrete-events.md), use `EventCalendar` when a process loops, retries or branches on a signal. Translate each SimPy suspension point into an event and keep the state needed to resume. A round dispatches one event.
- For [interrupts, priority service and message passing](references/event-handlers.md), compose `InterruptibleTimer`, calendar-bound `Resource`, `Store` and `EventCondition`.
- For [discrete choice models](references/choice-models.md), fit or import multinomial logit coefficients and use `Process.choose()` for a known menu or `policy.choose(...)` in a machine for live alternatives. Include the outside option when actors can decline.
- For [mixed logit with persistent preferences](references/mixed-logit.md), group observed choices by actor ID, fit the distribution of coefficients and preserve actor identities across decisions.
- For [agents acting in rounds](references/scheduled-plans.md), use `Population`, `Each` and `Call` to specify which actors and rules run in which order.
- For [agent-led causal study design](references/causal-cli.md), use `ep causal` to construct treatments, decisions, visibility and paths yourself. Inspect hypothetical branches before binding participant models.
- For [structural causal models](references/causal.md), declare interventions and measurements with `Hypothesis`. Use `CausalStudy.propose` for a separate scientist model when requested. Review proposed paths, cross treatments and fit the SCM to completed runs.
- For [generative agents](references/generative-agents.md), use `MemoryStream` for a private observation log and `Ask` to write reflections or revise a plan. Inspect a saved run with `replay_steps` without calling a model.
- For [equilibrium and best responses](references/equilibrium.md), iterate simulated expectations, check unilateral deviations on fresh seeds or solve differentiated-product pricing and merger counterfactuals in Rust.
- For [empirical calibration](references/calibration.md), use `plan.fit(data=...)` to bind observations to population inputs or summary targets. Reserve unseen people, examine subgroup errors and generate an interactive report.
- For [cross-validation and model comparison](references/calibration.md#compare-models-on-shared-folds), put named `CalibrationPlan` candidates in `CrossValidation`. Preview fold assignments, keep related rows together and compare held-out errors against a training baseline.
- For [parameter estimation](references/moments.md), use GMM or simulated method of moments to fit a simulation or equilibrium to observed statistics, including demand estimation with instruments.

## Check the experiment

Use fixed inputs first. Check the event order at ties, outstanding work at the horizon, `stop_reason` and `rejections`. For a SimPy comparison, give both engines the same arrival and service records. Compare individual outcomes and times before comparing aggregate statistics.

To vary service times, use `.wait(Process.randint(1, 6))` and `.replicate(n)`. The same trial seed applies across grid cells. Fixed inputs alone produce identical replications. Summarize `results.rows["runs"]` by the `param.*` columns, keeping the seed for paired comparisons.

For a trusted design, compare `design.run(backend="rust", optimize=True).rows` with the Python result on a small grid. See `edsl:edsl-shared-state-rust` for compilation, typed execution checks and timing. If a survey interview drives the changes to shared state, use `edsl:edsl-shared-state`.
