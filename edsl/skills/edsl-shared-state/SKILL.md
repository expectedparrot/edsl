---
name: edsl-shared-state
description: Share state across EDSL survey respondents and interviews. Use for survey quotas, balanced assignments, group decisions, live poll results, stateful survey questions, concurrent submissions and retrieving a human survey's state.
tags: [edsl, shared-state, state-machine, survey]
---

# Shared state in surveys

Start with who should see each update. For example, all respondents in a study can share one quota, while each discussion group has its own poll. Pick a stable scope key for that group and a stable respondent ID for each person.

## Connect the survey

Build Machine JSON incrementally with `ep state init`, `field`, `command` and `effect`. `ep state evaluate` checks an expression without writing state, and `ep state syntax` lists the allowed constructors.

1. Define typed fields, atomic commands, requirements, public views and completion on a `Machine`. Keep Python callbacks and model calls outside the serialized definition. Name the machine in `SharedState`. Each `SharedStateMap` holds exactly one machine and its `state_id`. The scope key selects the state space that the backend persists. See [machine definitions and scopes](references/machines-and-scopes.md).
2. Put reads, questions and writes in the order respondents should encounter them. Pass typed references such as `question.answer` into commands. Read again to display an updated value. See [worked examples](references/examples.md).
3. Check eligibility and reserve the last place in the same command. Two people can see the same availability before either submits. Decide what a rejected or repeated submission should do. See [quotas and live results](references/quotas-and-live-results.md).

## Rehearse and run

- Save a versioned map with `board.git.save("board.ep")`. Load a commit or tag with `SharedStateMap.git.load("board.ep", ref="launch")`.
- Use `ep state explore survey.ep` to walk through interviews, `ep state stress-test` to interleave submissions and `ep state check` to test invariants over reachable states. For individual transitions, use `ep state simulate` or `ep state playground`. See [CLI inspection and testing](references/cli.md).
- For model interviews, use `ep run jobs.ep --local --output results.ep` or `job.run(offload_execution=False)`. Remote job execution refuses shared state. Local execution still needs access to any providers used. Reuse the scope key and serialized state map on resume. See [execution and provenance](references/survey-execution.md).
- For [human surveys](references/human-surveys.md), check compatible question types and settings before publishing with `ep humanize create`. Inspect deployed state with `ep humanize state current UUID` or `ep humanize state events UUID`.
- Review saved state with `ep results state --file results.ep` or `ep state explore results.ep` for a read-only replay. Add `--output replay.html` to the explorer for offline review. Exports can contain private state and answers.

For respondent-level branching and recovery, see `edsl:edsl-orchestration`. For standalone models driven by a schedule or event clock, see `edsl:edsl-simulations`. For machine compilation, see `edsl:edsl-shared-state-rust`.

For multi-agent conversations or follow-up surveys with private prior answers, use the runnable examples in `edsl:edsl-orchestration` (`ep skills show edsl-orchestration --reference references/rounds.md`).
