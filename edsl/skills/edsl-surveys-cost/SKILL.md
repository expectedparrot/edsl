---
name: edsl-surveys-cost
description: Estimate job costs, audit recorded prices for fresh and cached model replies, and manage low-balance alerts.
tags: [edsl, reference]
---

# EDSL cost tools

For a completed study, run `ep results cost results.ep`. The known uncached subtotal counts explicitly priced cache misses. Cached response values are shown separately. A null `actual_cost_usd` means the saved file cannot establish the new charges. Read the counts of unpriced calls, unknown cache status and retries before recording a total. Older packages may lack cache-hit flags.

Use `ep jobs cost jobs.ep` to estimate a saved job and `ep results cost results.ep` to inspect recorded response costs. Estimates depend on model pricing, prompt size, iteration counts, token overrides, and skip logic; consult [estimation details](references/estimation-details.md) and [calibration and branching](references/calibration-and-branching.md) for calculation details.

For a handoff from JSON, run `ep inspect pilot.json --save pilot.ep` and then `ep results cost pilot.ep` on the saved package. Use `by_cache_status` for the recorded amounts, and `issues` for replies with a missing price or unknown cache status. A numeric zero counts as priced. A missing price is unknown even for a cache hit. Increase `--issue-limit` when the total exceeds the sample. Compare with the provider or account ledger for actual charges.

For a failed or partially failed remote job, run `ep jobs status JOB_UUID` and read `commands.results` and `commands.errors` when provided. Download published answers from that job before reconciling costs. If finance supplied only the Results UUID, `ep jobs status --results RESULTS_UUID` locates the job. A difference between the reported total and costs in the returned rows needs itemized evidence to attribute it to a particular interview.

Use `ep balance` to inspect the configured account balance and `ep balance alert` to manage low-balance notifications. Cost estimates and alerts are EDSL features; study budget approval and whether to run a job are separate workflow decisions.

When filing a delivery with both a job ID and a Results receipt, use `ep jobs results JOB_UUID --results RESULTS_UUID --output delivery.ep`. For a read-only check, use `ep jobs status JOB_UUID --results RESULTS_UUID`. A mismatch returns the supplied and published IDs in `error.details`. Preserve any existing delivery and report the discrepancy.

For a spreadsheet of job IDs and Results receipts, run `ep jobs audit-receipts register.csv --job-column run_id --receipt-column receipt --output reviewed.csv`. Use `--exceptions-only` for a chase list. It preserves original rows and labels, reads one metadata record per distinct job, and distinguishes unpublished receipts from inaccessible records.

When a finished job has no Results receipt yet, check `latest_job_run_details.results_available` in `ep jobs status JOB_UUID`. If true, `ep jobs results JOB_UUID --output results.ep` recovers the available rows and original survey from that run. A partial failure also has an error-report command.
