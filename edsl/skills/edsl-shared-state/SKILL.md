---
name: edsl-shared-state
description: Design, validate, run, and inspect EDSL shared-state machines for durable state shared across interviews. Use when responses update common state, adaptive mechanisms, quotas, or scoped group state are required.
tags: [edsl, shared-state, state-machine]
---

# State shared across interviews

`Machine` defines typed fields, commands, requirements, views and completion. `SharedState` groups named machines. `SharedStateMap` selects a state space by scope key. The execution backend persists it. Machine definitions are serializable data and exclude Python callbacks and model calls.

Attach state reads, questions and writes in execution order. Pass a typed answer reference such as `question.answer`. Reuse the scope key and serialized state map on resume. `ep state simulate` dry-runs transitions locally. Use `ep state explore survey.ep` for a local browser walkthrough or `ep state explore results.ep` for read-only replay. Add `--output replay.html` for offline sharing. Use `ep state stress-test` to check randomized interview schedules locally (see `references/cli.md`).

Use `ep state init` to author a machine and `ep state evaluate` to test expressions locally.

Use `ep state check --file machine.json --cases transitions.json` for bounded reachability checks or `ep state playground --open` to try individual commands.

[Machine definitions and scopes](references/machines-and-scopes.md) · [Survey execution and provenance](references/survey-execution.md) · [Worked examples](references/examples.md) · [CLI validation and simulation](references/cli.md). For respondent-level branching and recovery see `edsl:edsl-orchestration`.
