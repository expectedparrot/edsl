---
name: edsl-shared-state
description: Design, validate, run, and inspect EDSL shared-state machines for durable state shared across interviews. Use when responses update common state, adaptive mechanisms, quotas, or scoped group state are required.
tags: [edsl, shared-state, state-machine]
---

# EDSL shared state

Use shared state when multiple interviews need to read or update durable, typed
state through explicit transitions. Keep the machine definition, its scope, and
its storage backend conceptually separate:

- `Machine` defines fields, commands, requirements, views, and completion rules.
- `SharedState` groups named machines into one state space.
- `SharedStateMap` selects a separate state space for each scope key.
- A runner or workflow backend persists state as the work executes.

Start from the invariant the mechanism needs to enforce, then express it in a
machine. Machine definitions are serializable data; do not put Python callbacks
or model calls inside a machine. Validate definitions and capability requirements
before executing them. See [machine design and scopes](references/machines-and-scopes.md).

For survey integration, attach state reads, questions, and writes in execution
order. Use typed answer references such as `question.answer`, not strings that
look like Python expressions. Pick a stable scope key for the participants who
share state, and reuse the same serialized state map when resuming a run. See
[survey execution and state provenance](references/survey-execution.md).

To run the machine with human respondents, use `edsl:edsl-humanize-shared-state`. It covers when Coopr runs a state step, how to rehearse with two participants, and how to monitor or publish a view.

For ten runnable research and business applications, open the catalog with
`ep skills show edsl-humanize-shared-state --reference SKILL.md`. It covers
recruitment quotas, balanced exhibit labels, adaptive product comparisons,
purchase reason discovery, pooled shipment forecasts, ranked investment
priorities, equipment reservations, meeting availability, capped training
budgets, and independent invoice reviews. Each guide links the survey design
to a reproducible multi-respondent outcome.

For a complete quota machine and survey, including the gender screener and stop rules for five women and five men, run `ep skills show edsl-humanize-shared-state --reference references/gender-quota.md`.

Use the [worked examples](references/examples.md) for a small Machine and a
survey integration pattern. Fetch it with
`ep skills show edsl-shared-state --reference references/examples.md`.

The `ep` CLI can validate, inspect, simulate, and explore serialized Machine JSON,
then inspect shared-state bindings in saved Results. It does not author a full
Machine interactively or persist the `state simulate` dry run. See
[shared-state CLI commands](references/cli.md).

This feature is experimental and versioned. Prefer the installed EDSL package's
schemas, CLI help, and matching references over examples from another release.
For multi-step assignment, branching, Humanize delivery, or respondent-level
workflow recovery, use `edsl-orchestration`; a workflow may use shared state as
one of its coordination mechanisms.
