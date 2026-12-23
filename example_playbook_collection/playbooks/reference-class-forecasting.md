# Forecast from comparable past cases

Use reference class forecasting to estimate a duration, cost or outcome from comparable historical projects. Show how case selection and missing data affect the forecast.

## Define the comparison before looking at outcomes

Specify the target, forecast date, unit of analysis, eligible population and inclusion rules. Define the outcome in common units with precise start and end events. Ask what information would have been available at the forecast date. Identify the source population, including failures and unfinished projects. Freeze the selection rule before choosing which cases to count.

For a new branch, forecast weeks from handover to the first day open to customers. A ribbon-cutting is a different event. A site still closed after twelve weeks provides a lower bound. Dropping all unfinished sites could make the estimate too optimistic.

## Assemble and check the evidence

Give each candidate a stable ID. Keep sources, dates, extracted values, units, conversions, inclusion decisions and reasons for unresolved or excluded cases. Reconcile duplicate accounts of one project. Group sites sharing a rollout, contractor or other common shock. Report case and independent group counts. Flag disputed values and keep missing observations distinct from zero.

## Forecast and test sensitivity

Use a short reproducible calculation on the frozen set. For time or cost, show the empirical distribution, median and decision-relevant quantiles with the quantile convention. For a binary outcome, show the event count and eligible denominator. Explain how unfinished cases affect interpretation. If the evidence is too sparse or biased, give bounds or an evidence collection plan.

Repeat the calculation after dropping each group in turn and under a defensible alternative eligibility rule. Report how far the answer moves. Present any target-specific adjustment separately with its rationale. Return the base rate or range, a case table, limitations and what would change the forecast.

## Save and resume

Read any existing `reference-class-forecasting.json`. Preserve the target definition, candidate records, dated membership snapshots, calculations and assumptions. Keep source captures and the calculation script alongside it. On revision, reproduce the earlier estimate before adding or correcting cases and explain the change. Record the realized outcome separately when it becomes available.
