---
name: edsl-surveys-cost
description: Estimate job costs, audit recorded prices for fresh and cached model replies, and manage low-balance alerts.
tags: [edsl, reference]
---

# EDSL cost tools

Use `ep jobs cost jobs.ep` to estimate a saved job and `ep results cost results.ep` to inspect recorded response costs. Estimates depend on model pricing, prompt size, iteration counts, token overrides, and skip logic; consult [estimation details](references/estimation-details.md) and [calibration and branching](references/calibration-and-branching.md) for calculation details.

For a handoff from JSON, run `ep inspect pilot.json --save pilot.ep` and then `ep results cost pilot.ep` on the saved package. Use `by_cache_status` for the recorded amounts, and `issues` for replies with a missing price or unknown cache status. A numeric zero counts as priced. A missing price is unknown even for a cache hit. Increase `--issue-limit` when the total exceeds the sample. Compare with the provider or account ledger for actual charges.

Use `ep balance` to inspect the configured account balance and `ep balance alert` to manage low-balance notifications. Cost estimates and alerts are EDSL features; study budget approval and whether to run a job are separate workflow decisions.
