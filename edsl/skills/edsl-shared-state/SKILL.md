---
name: edsl-shared-state
description: Design, validate, run and inspect EDSL shared-state machines across interviews. Use for quotas, balanced assignment, live results such as poll tallies and averages, adaptive mechanisms, and retrieving a human survey's state.
tags: [edsl, shared-state, state-machine]
---

# State shared across interviews

`Machine` defines typed fields, commands, requirements, views and completion. `SharedState` names the machine, and a `SharedStateMap` holds exactly one machine plus its `state_id` and selects a state space by scope key. The execution backend persists the state. Machine definitions are serializable data and exclude Python callbacks and model calls. A `SharedStateMap` is an EDSL object: `.git.save("board.ep")` stores it as a versioned package, and `SharedStateMap.git.load("board.ep", ref="launch")` loads a committed or tagged version (see [machine definitions and scopes](references/machines-and-scopes.md)).

Attach state reads, questions and writes in execution order. Pass a typed answer reference such as `question.answer`. Reuse the scope key and serialized state map on resume. `ep state simulate` dry-runs transitions locally. Use `ep state explore survey.ep` for a local browser walkthrough or `ep state explore results.ep` for read-only replay. Add `--output replay.html` for offline sharing. Use `ep state stress-test` to check randomized interview schedules locally and `ep state check` to verify an invariant or completion across reachable states (see `references/cli.md`). `ep state playground` tries commands on a standalone Machine.

For compilation, simulation benchmarks or game self-play, see `edsl:edsl-shared-state-rust`.

For model interviews, run locally with `ep run jobs.ep --local --output results.ep` or `job.run(offload_execution=False)`. Remote job execution refuses shared state. Local execution still needs access to any model providers used.

For human respondents, publish the survey with `ep humanize create` and read its state with `ep humanize state current UUID` or `ep humanize state events UUID`. Some question types and settings can't be combined with shared state. See [human surveys](references/human-surveys.md) first. For worked examples, see [screening against quotas and showing live results](references/quotas-and-live-results.md).

[Machine definitions and scopes](references/machines-and-scopes.md) · [Survey execution and provenance](references/survey-execution.md) · [Human surveys](references/human-surveys.md) · [Worked examples](references/examples.md) · [CLI validation and simulation](references/cli.md). For respondent-level branching and recovery see `edsl:edsl-orchestration`.
