---
name: edsl-shared-state
description: Design, validate, run, and inspect EDSL shared-state machines for durable state shared across interviews. Use when responses update common state, adaptive mechanisms, quotas, or scoped group state are required, including in surveys published to human respondents, and to retrieve a human survey's state.
tags: [edsl, shared-state, state-machine]
---

# State shared across interviews

`Machine` defines typed fields, commands, requirements, views and completion. `SharedState` names the machine, and a `SharedStateMap` holds exactly one machine plus its `state_id` and selects a state space by scope key. The execution backend persists the state. Machine definitions are serializable data and exclude Python callbacks and model calls. A `SharedStateMap` is an EDSL object: `.git.save("board.ep")` stores it as a versioned package, and `SharedStateMap.git.load("board.ep", ref="launch")` loads a committed or tagged version (see [machine definitions and scopes](references/machines-and-scopes.md)).

Attach state reads, questions and writes in execution order. Pass a typed answer reference such as `question.answer`. Reuse the scope key and serialized state map on resume. `ep state simulate` dry-runs transitions locally. Use `ep state explore survey.ep` for a local browser walkthrough or `ep state explore results.ep` for read-only replay. Add `--output replay.html` for offline sharing. Use `ep state stress-test` to check randomized interview schedules locally (see `references/cli.md`).

For human respondents, publish the survey with `ep humanize create` and read its state with `ep humanize state current UUID` or `ep humanize state events UUID`. Some question types and settings can't be combined with shared state. See [human surveys](references/human-surveys.md) first.

[Machine definitions and scopes](references/machines-and-scopes.md) · [Survey execution and provenance](references/survey-execution.md) · [Human surveys](references/human-surveys.md) · [Worked examples](references/examples.md) · [CLI validation and simulation](references/cli.md). For respondent-level branching and recovery see `edsl:edsl-orchestration`.
