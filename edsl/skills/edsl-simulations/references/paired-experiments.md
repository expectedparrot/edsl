# Paired simulation experiments

Use this guide to compare mechanisms, measure saved simulation results offline,
or ask how often several outcomes changed together. A pair consists of two
treatment settings for the same seed with the other grid axes held fixed.

- **Saved runs already contain the outcomes.** Go straight to
  [compare saved runs](#compare-saved-runs). No model calls or Rust build are needed.
- **The measurement is missing.** Derive it from recorded columns if possible.
  A terminal row cannot recover an unrecorded history or private actor state.
- **The mechanism is missing.** Define who observes what, who decides and when
  updates become visible in a [scheduled plan](scheduled-plans.md) or
  [process](processes.md). A signed path in a [causal study](causal-cli.md)
  records a prediction. The simulation rules generate the outcomes.

## Measure a plan or saved runs

For a [process queue](processes.md) recording lists of completed and abandoned
requests, choose the command that matches the input file. Use fresh output
paths. These examples assume a saved plan or results with the explicit
record columns `completed` and `abandoned`.

```bash
ep state plan queue.json --measure served count completed --measure left count abandoned -o measured.plan.json
ep state measure queue.runs.json --add served count completed --add left count abandoned -o measured.runs.json
```

Both accept `NAME OP COLUMN` with `count`, `sum`, `mean` or `median`. For Boolean
indicators, the sum counts successes and the mean gives their share. An empty
mean or median is null. Decide what an empty group means before comparing
numeric outcomes. Check for unfinished requests at the horizon before treating
departures and completions as exhaustive.

In Python, call `plan.measure(...)` before execution or `results.measure(...)`
on a `SimulationResults` object afterward. Both return new objects. Use
`field("completed").length()` for a count. Within one call expressions read
the original named record columns, `current_value("round")` and
`current_value("seed")` (text). Adding plan measurements leaves the schedule
and random draws unchanged. Offline measurement retains event and decision logs.

## Run a small paired experiment

Does listening more closely to a group speed up agreement while preserving
its initial mean? Four people start at 0, 0.25, 0.75 and 1. Each moves a
fraction of the way to the mean. Simultaneous updates use one snapshot.
In random order each move changes the mean seen by the next person.

Run this Python pilot in a fresh directory. It uses the installed example's
study and actor rules. The study varies `weight` over four values and measures
`mean`, `drift` and `rounds`. Absolute drift captures shifts that cancel in
an average across seeds.

```python
from dataclasses import replace
from pathlib import Path
from edsl.examples.shared_state.paired_opinions import study
from edsl.examples.shared_state.simulation_plans import opinions
from edsl.sharedstate import choose, current_value, field

design = study()
Path("study.json").write_text(design.to_json(), encoding="utf-8")
runs = {}
for mode in ("simultaneous", "random"):
    base = replace(opinions(mode), max_rounds=100, history=True)
    delta = field("mean") - 0.5
    measured = base.measure(
        drift=choose(delta < 0.0, delta * -1.0, delta),
        rounds=current_value("round"),
    )
    plan = design.bind(measured).replicate(4)
    Path(f"{mode}.plan.json").write_text(plan.to_json(), encoding="utf-8")
    result = plan.run()
    assert all(r["stop_reason"] == "until" and r["rejections"] == 0
               for r in result.rows["runs"])
    Path(f"{mode}.runs.json").write_text(result.to_json(), encoding="utf-8")
    runs[mode] = result

comparison = design.scm.compare(
    runs, treatment="weight", baseline=0.25, tolerance=1e-10, history=True
)
Path("comparison.json").write_text(comparison.to_json(), encoding="utf-8")
```

For a larger compiled example, run
`python -m edsl.examples.shared_state.paired_opinions --seeds 1000` from a
fresh directory with Cargo installed. It writes the study, plans, results,
comparison and HTML report to `artifacts/paired-opinions`.

## Compare saved runs

Run this command alongside the pilot files. Substitute your own study,
treatment and input labels for another experiment. A single `--runs` entry
compares levels within one mechanism. The first label sets the reference
for differences between mechanisms.

```bash
ep causal compare study.json --treatment weight --baseline 0.25 \
  --runs Simultaneous simultaneous.runs.json --runs "Random order" random.runs.json \
  --history --patterns --tolerance 1e-10 -o paired.html
```

Check exit code, JSON `status` and `warnings`. Verify `data.seeds` and
`data.reference`. Require one row per seed and treatment cell, the same
complete grid and seeds across models, finite outcomes and zero rejections.
Check stopping reasons separately. Omit `--history` unless every trial has
all rounds from zero through its terminal row. In a process simulation a
round counts dispatched events, so equal round numbers may represent
different simulated times.

- Read `data.summary` or `comparison.summary.to_dicts()` by model, outcome,
  alternative level and fixed treatments. `change` averages alternative minus
  baseline within seeds. `difference` subtracts the reference model's paired
  change. These total changes include indirect effects.
- For joint outcomes, use `data.patterns` with `--patterns` or
  `comparison.patterns.to_dicts()`. Sum `count` across matching `directions`
  within one model, level and fixed setting. Divide once by `n`. For faster
  agreement with no increase in drift, select `rounds == "lower"` and
  `drift` in `{"lower", "unchanged"}` regardless of `mean`. Multiplying
  marginal shares would assume independence.
- Inspect `comparison.pairs` or click a pattern in the HTML report. Switch
  outcomes with the same seeds selected. **Largest disagreement** picks a
  trial where models diverge. Use the round slider to investigate why.
  A selected exception illustrates a mechanism and cannot establish its frequency.
- `--tolerance` sets one absolute threshold for direction counts across all
  outcomes. It leaves mean changes and standard errors intact. Standard errors
  describe Monte Carlo uncertainty across independent seeds and are unavailable
  for a single pair. Repeating a deterministic trial adds no information.
  Check that common seeds actually align the relevant draws and initial states.

Choose `-o comparison.json` on a fresh path for a portable comparison.
Reopen it with `CausalComparison.from_json` and call `.report("review.html")`
to inspect it offline. Both formats contain trial outcomes and seed IDs.
Keep original plans for reruns. A live `Ask` step can invoke a model again.
Use the saved comparison to inspect existing evidence without inference.
