# Social science hypotheses and structural causal models

For a coding agent leading the design, use the [incremental CLI guide](causal-cli.md).
For changes between specific treatment levels, derived outcomes or differences
between mechanisms, use [paired experiments](paired-experiments.md).
Use the fitted SCM below to estimate structural equations.

Choose interventions, their levels, the unit of analysis and measurable
outcomes before running subjects. The hypothesis defines the experiment.
The state machines define the behavior that produces the data.

```python
from edsl.sharedstate import Hypothesis, SCM, FittedSCM
from edsl.examples.shared_state.auction_scm import auction

h = Hypothesis(
    "Increasing a bidder's budget raises the closing price.",
    vary={f"budget{i}": [50, 100, 150] for i in (1, 2, 3)},
    measure=["final_price"],
)
scm = h.scm({"final_price": dict.fromkeys(h.vary, "positive")})
plan = SCM.from_json(scm.to_json()).design(auction())
results = plan.run(backend="python")
assert len(results.rows["runs"]) == 27
fit = scm.fit(results)
print(fit.effects.to_dicts())
forecast = FittedSCM.from_json(fit.to_json()).predict(budget1=50, budget2=100, budget3=150)
```

1. Match treatments to `Param` names and measurements to numeric record columns.
   Document units with `descriptions`. For ordinal labels supply explicit
   numeric `scores` by treatment and label. Keep private treatments out of
   other actors' `Ask` scenarios.
2. Use `h.propose(model)` to ask an EDSL model about each candidate path.
   The four options are positive, negative, unknown and omit. Review
   `scm.to_dot()` before running. Save `scm.to_json()`, including the model
   specification and answers. Without a model, `h.scm()` includes every
   treatment as a parent of each outcome. To model mediation, list the
   mediator first in `measure` and declare it as a parent of a later outcome.
3. Save the grid plan, execute with `backend="rust"` for larger runs, and
   check rejections, possible censoring and cell counts. For stochastic
   outcomes use `plan.replicate(n)` with enough independent trial seeds.
   Save results separately for replay. Report reused subjects or policies.
4. Fit additive equations with `scm.fit(results)`. Standard errors use CR1
   clustering across cells sharing the same seed when replicated, otherwise
   HC3. For observed data pass a list of records or an EDSL Dataset with the
   declared variable names. Raw tables skip the simulation grid checks. Check
   missingness, assignment, overlap and possible confounders separately.
5. Inspect `fit.effects` and `fit.equations`. A sign is a prediction. Coefficients
   are unrestricted. An intervention on a mediator replaces its equation in
   `fit.predict`. Justify assumptions about mediator confounding explicitly.
   Keep inference about simulated subjects separate from human behavior.

The full example is `python -m edsl.examples.shared_state.auction_scm`.
Use `--paper 2404.11794v2.pdf` with pypdf to refit the plotted auctions, plus
`--ollama MODEL_TAG` for the proposal and 21 private exit decisions. Then run
`python -m edsl.examples.shared_state.auction_report` to inspect the comparison.

## From a verbal claim to a decision sequence

Use `CausalStudy.propose(text, model=scientist)` for a new one-shot, finite
choice experiment. It proposes roles, measurements, numeric treatments,
menus, direct paths and the order of actions. The response is validated
JSON. Inspect `study.to_json()`, `study.scm.to_dot()`, `study.run_count` and
`study.decision_count`. Verify that the question wording, units, option
labels, payoffs and information available to participants make sense.
Use `study.check_visibility(decision_name=["allowed_input", ...], ...)`
with the exact set of inputs for every decision.

- `study.design(model)` or `study.design({"buyer": buyer, "seller": seller})`
  builds ordinary EDSL machines and Ask steps. Each participant receives only
  declared observations. Save the study, plan and results independently.
- `study.intervene("offer")` promotes the offer to an experimentally assigned
  value and retains downstream decisions with their other required inputs.
  Compare the assigned grid to what the endogenous actor actually chose.
- `results.decision_support(other_results)` counts repeated visible scenarios
  for the same machine and question/model specification. Check the number
  of distinct inputs before interpreting standard errors.
- `study.scm.fit(results, allow_partial=True)` reports rank-deficient equations
  in `fit.issues`. Keep those estimates missing and investigate the lack of
  variation. Report sensitivity to wording and treatment support.

For a local example use `python -m edsl.examples.shared_state.wage_study`
with `--propose`, inspect the design, then run with `--run` and
`--sensitivity` separately. Use `--replay` and `--report` for offline review.
