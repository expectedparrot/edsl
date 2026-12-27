# Learning to bid in the EDSL job market

From the EDSL checkout, with a Rust toolchain and the local EDSL installation, run

```sh
python -m examples.job_search_equilibrium
```

Open `artifacts/job_search_equilibrium/index.html`. Python constructs and compiles the
declarative EDSL plan and packages the output. A native Rust driver keeps the compiled
market open with `--require-typed`. It fits the beliefs and measures deviations.
The driver also runs independently via `cargo run --release --locked --manifest-path
/path/to/examples/job_search_equilibrium/Cargo.toml` from the output directory
once the plan and executable exist.

## Run with the general equilibrium solver

Run `python -m examples.job_search_equilibrium.general` from the repository root.
This version uses the same bidding plan and the shared Rust solver for both stages.
It estimates competition with 99 active workers, grouping final hire thresholds by
job quality. A second plan returns the 100th worker and tests 27 combinations of
search effort, bid adjustment and application limits against the frozen population.
The payoff subtracts reservation wage when employed, listing costs and application fees.
Only the entrant may deviate. The two stages have separate validation results.
Check both statuses before interpreting an apparent equilibrium. The audit still
runs on the last forecast if validation fails, so the two diagnostics can be compared.

Inspect `artifacts/equilibrium/competition_results.json` and
`artifacts/equilibrium/entrant_results.json` alongside their serialized problems.

## Two questions

What is the chance my bid ranks first? What is the chance I get an offer,
including when other applicants turn it down? Each version uses the same paid
search market, worker types, task vectors, application fees and matching rules
from `edsl/examples/shared_state/job_search.py`. The second version estimates a
lower competition threshold for jobs that go down their candidate list.

## Worker policy

Let y be the five-dimensional dot product of skills and job requirements, r the
worker's reservation wage and v = y − r. Group jobs by expected productivity for
a random worker, half the sum of the job's coordinates. There are ten groups
with interior boundaries 0.75, 0.875, …, 1.75. For each group estimate G(v),
the probability that v exceeds the competing threshold. A vacant job has a
threshold below zero.

Employers prefer larger margins m = y − wage. Under a symmetric increasing
first-price rule, bidding as if the worker's surplus were t gives expected
gross utility (v − m(t)) G(t). The envelope condition gives

```text
m(v) = v − integral from 0 to v of G(u) du / G(v)
wage = y − m(v)
```

The plan interpolates 81 probability knots between zero and five and integrates
each linear segment exactly. Its initial CDF approximates two independent
uniform rival surpluses on [0, 2.1], which reproduces the earlier two-rival
wage rule to grid precision. Workers apply when estimated gross utility covers
their application cost. Each bid is evaluated separately.

Before buying listings, workers integrate over 24 hypothetical jobs using
12 Halton points and their complements. If p is the unconditional probability
of a successful application per listing, R the expected gross return per
listing, and C the expected application expense per listing, the marginal
value after buying j listings is (1 − p)^j R − C. Workers buy another draw
while this exceeds the price. This approximation values the first success.
The actual matching process allows workers to keep the highest wage offered.
The initial policy in the report uses the same search approximation as both
fitted policies, so it differs from the original single-market example.

## Estimation and validation

* Use 2,048 fixed market seeds starting at 100,000. Hold worker zero out of
  search while estimating what an entrant faces against 99 potential rivals.
  The threshold is the top bidder's surplus or the eventual hire's surplus.
  Use every job, including those without a hire.
* Mix 22% of the estimated CDF into the previous one. Give the estimate a
  0.01% increasing component to keep bidding monotone in thin regions. Stop
  when the root mean squared discrepancy against the unsmoothed response
  stays below 0.005 for three iterations. Weight bins by job frequency and
  knots equally. Stop with a failure after 50 iterations.
* Freeze the table and restore all 100 workers. Evaluate on 4,096 new seeds
  starting at 1,200,000. Report both the average forecast and calibration
  across ten probability bands. The test market includes all workers, so
  its threshold discrepancy also reflects the extra entrant.
* In four paired checks only worker zero changes policy. Buy one more or one
  fewer listing when feasible, or bid as if v were 5% higher or lower and
  reevaluate application profitability. Wage tests condition on buying at
  least one listing. Payoff is wage less reservation wage if employed, minus
  all costs. The reported standard errors use paired market differences.

These are approximate fixed points within a restricted policy class. Grouping
jobs omits within-group differences. The offer threshold approximates the
effect of rival withdrawals and can change when the worker enters. The checks
do not jointly optimize search and a portfolio of contingent bids.

## Reuse the fitted rules

`first_plan.json` and `offer_plan.json` are ordinary simulation plans with frozen
probabilities and integrals. The files ending in `_training.json` contain each
iteration's diagnostics and the final CDF. The files ending in `_report.json`
include held-out statistics, calibration counts and deviations.

```python
from pathlib import Path
from edsl.sharedstate import Simulation

root = Path("artifacts/job_search_equilibrium")
plan = Simulation.from_json((root / "offer_plan.json").read_text())
with plan.compile(optimize=True).worker() as market:
    baseline = market.run(seed=3_000_000)
    cheaper = market.run(seed=3_000_000, parameters={"price": 0.00625})
```

That comparison holds beliefs fixed. To estimate beliefs after a permanent
price change, change the initial price in the design and refit.
