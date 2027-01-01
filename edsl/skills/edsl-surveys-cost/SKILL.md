---
name: edsl-surveys-cost
description: Estimate job costs, audit recorded prices for fresh and cached model replies, and manage low-balance alerts.
tags: [edsl, reference]
---

# Estimated and recorded costs

For SQL comparisons by model, question type or survey wave, see `edsl:edsl-results-inference`.

`ep jobs cost jobs.ep` estimates the survey job only. When presenting estimates through the Research Agent, explain that Research Agent compute costs are deducted separately from the same credit balance. `ep results cost results.ep` separates explicitly priced fresh replies from cached values, unpriced replies and unknown cache status. A recorded zero is priced. Null `actual_cost_usd` means the package cannot establish new charges. Inspect `by_cache_status` and `issues` before recording a total. [Estimation details](references/estimation-details.md) · [Calibration and branching](references/calibration-and-branching.md).

For a JSON delivery, convert with `ep inspect pilot.json --save pilot.ep` and audit the saved copy. Use `--by-question` for item costs and `--issue-limit` for more missing-price examples. Use the provider or account ledger to confirm charges.

Recover published answers and errors through the commands in `ep jobs status UUID`. A finished job with `latest_job_run_details.results_available` can yield rows via `ep jobs results UUID --output results.ep` even before a Results receipt appears.

| Receipt task | Command |
| --- | --- |
| Locate the job for a Results UUID | `ep jobs status --results RESULTS_UUID` |
| Verify a job/Results pair | `ep jobs status JOB_UUID --results RESULTS_UUID` |
| Download that pair | `ep jobs results JOB_UUID --results RESULTS_UUID --output delivery.ep` |
| Audit a register | `ep jobs audit-receipts register.csv --job-column run_id --receipt-column receipt --output reviewed.csv` |

`--exceptions-only` preserves original rows with discrepancies. Unpublished and inaccessible receipts have separate statuses. Manage account alerts with `ep balance alert`.
