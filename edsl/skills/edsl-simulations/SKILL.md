---
name: edsl-simulations
description: Use ep causal to design experiments incrementally. Generate structural causal models (SCMs) from social science hypotheses and estimate treatment effects.
---

# Causal simulations in EDSL

- For [agent-led causal study design](references/causal-cli.md), use `ep causal` to construct treatments, decisions, visibility and paths yourself. Inspect hypothetical branches before binding participant models.
- For [structural causal models](references/causal.md), declare interventions and measurements with `Hypothesis`. Use `CausalStudy.propose` for a separate scientist model when requested. Review proposed paths, cross treatments and fit the SCM to completed runs.
