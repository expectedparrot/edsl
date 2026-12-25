---
name: edsl-shared-state
description: Design, validate, run and inspect EDSL shared-state machines for interviews and simulations. Model discrete events, SimPy queues and timeouts with EventCalendar. Use for quotas, balanced assignment, live results such as poll tallies and averages, adaptive mechanisms, and retrieving a human survey's state.
tags: [edsl, shared-state, state-machine, simulation, discrete-event, simpy]
---

# State machines for interviews and simulations

`Machine` defines typed fields, commands, requirements, views and completion. `SharedState` groups named machines. `SharedStateMap` selects a state space by scope key. The execution backend persists it. Machine definitions are serializable data and exclude Python callbacks and model calls.

Attach state reads, questions and writes in execution order. Pass a typed answer reference such as `question.answer`. Reuse the scope key and serialized state map on resume. `ep state simulate` dry-runs transitions locally. Use `ep state explore survey.ep` for a local browser walkthrough or `ep state explore results.ep` for read-only replay. Add `--output replay.html` for offline sharing. Use `ep state stress-test` to check randomized interview schedules locally and `ep state check` to verify an invariant or completion across reachable states (see `references/cli.md`). `ep state playground` tries commands on a standalone Machine.

For interactions among machines without a survey, use `Simulation`, `Population` and a schedule of `Each` and `Call` steps. Use `ep state plan --example opinions --grid '{"weight":[0,0.5,1]}' -o plan.json` to build a design, `ep state plan plan.json` to check it, and `ep state run-plan plan.json --backend python -o tables.json` to save runs, rounds and optional events. Other examples include `market`, `epidemic` and `schelling`. Inspect stop reasons and rejections before interpreting results.

For a discrete-event simulation or a SimPy port, use `EventCalendar` to process one event per round. The [single-server queue](references/discrete-events.md) shows how to translate a timeout, preserve FIFO ties, compare service times and save the plan. Keep resource ownership and cancellation rules in the machine.

For compilation, simulation benchmarks or game self-play, see `edsl:edsl-shared-state-rust`.

For a frozen decision rule, import `Dense` and `NeuralNetwork` from `edsl.sharedstate`. Use `policy.forward(...)` for a numeric check and `policy.predict(...)` to build the machine expression. Import fitted dense models with `NeuralNetwork.from_sklearn(model, inputs=[...])` or `from_torch`. Check feature order, preprocessing, output labels and score agreement before deploying. All coefficients travel with the machine. See the neural policy example in the simulation plans guide.

For model interviews, run locally with `ep run jobs.ep --local --output results.ep` or `job.run(offload_execution=False)`. Remote job execution refuses shared state. Local execution still needs access to any model providers used.

For human respondents, publish the survey with `ep humanize create` and read its state with `ep humanize state current UUID` or `ep humanize state events UUID`. Some question types and settings can't be combined with shared state. See [human surveys](references/human-surveys.md) first. For worked examples, see [screening against quotas and showing live results](references/quotas-and-live-results.md).

[Machine definitions and scopes](references/machines-and-scopes.md) · [Survey execution and provenance](references/survey-execution.md) · [Human surveys](references/human-surveys.md) · [Worked examples](references/examples.md) · [CLI validation and simulation](references/cli.md). For respondent-level branching and recovery see `edsl:edsl-orchestration`.
