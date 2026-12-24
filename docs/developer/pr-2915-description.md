## How does one person's answer become another person's question?

Alice has ten tokens. She offers Bob four. Bob sees “You were offered 4 of 10 tokens.” If he accepts, they earn six and four. If he rejects, both earn zero.

EDSL already knows how to ask both questions. The interesting part is everything between them. Bob has to wait for Alice. He should see the offer from his own group. Each player should learn their own payoff. And if we give Bob's seat to a model, all those rules should stay put.

This PR lets us **save those rules as data**. A researcher can build an experiment, rehearse it with scripted decisions, and run it locally with browser participants, EDSL models, or a mix. In the ultimatum game, changing Bob from a human to a model leaves the entire serialized `workflow` equal. The execution plan says who answers.

[Read the developer walkthrough](https://github.com/expectedparrot/edsl/blob/feat/declarative-experiment-workflows/docs/developer/experiments-as-data.md) for the path from Alice's offer to Bob's prompt and a crash that tests whether a group can harvest the same resource twice.

## Try it in a minute

Run these commands from a fresh directory with this branch's `ep`. They make no model calls.

```sh
ep orchestration templates rehearse ultimatum --output games
ep orchestration check-item games/reject --step g1-r1-respond --participant group-1-responder
```

Look at `data.questions.accept`. That's the question Bob actually received. The four came from Alice's committed answer.

Why does each two-round rehearsal report **eight completed items**? Each round includes one offer, one response, and two separate acknowledgements. The next offer waits until both people press Continue. That little detail is part of the experiment, and it explains why the runtime tracks individual work items separately from steps.

## What to review

Most of the diff is serialized data for **59 templates and 485 rehearsal cases**. Pick one case and follow it through the runtime before reading the catalog.

1. **What gets saved?** Start with [ultimatum.json](https://github.com/expectedparrot/edsl/blob/5ad83373148e551095afd4d3bc2bc570234e3df3/edsl/workflows/template_data/ultimatum.json) and `ExperimentTemplate.expand` in `edsl/workflows/templates.py`. Parameterized templates and the incremental `ep orchestration author` commands both produce a validated `WorkflowExperiment`. The latter lets developers assemble saved surveys, bind earlier answers, and add rehearsal cases without writing serialized expression trees by hand.
2. **What can each participant know?** Follow `definition.py`, `rendering.py`, and `live.py` under `edsl/workflows/`. Check dependencies, visibility, participant history, and dynamic bounds separately. In a simultaneous matrix game the public payoff table is visible while current choices stay sealed. In the sequential message treatment, the second player sees the first player's committed choice and message before deciding. That's a change in the protocol.
3. **What survives interruption?** Read `WorkflowCoordinator.submit` and `recover` alongside [the stateful tests](https://github.com/expectedparrot/edsl/blob/5ad83373148e551095afd4d3bc2bc570234e3df3/tests/workflows/test_stateful_templates.py). One test interrupts a harvest after the ledger changes and before the workflow receives confirmation. Restart must finish the work item while leaving the stock and earnings intact. Also review persisted deadlines, releases, observation IDs, and bounded retries for malformed model replies. A retry must leave the original clock running.
4. **Can we reopen it?** Review `edsl/sharedstate/serialization.py` and the workflow store. Workflow format v5 shares definitions within a document and retains support for earlier inline definitions. Check pinned definitions and round trips for ranked and allocated answers.

The [template guide](https://github.com/expectedparrot/edsl/blob/5ad83373148e551095afd4d3bc2bc570234e3df3/docs/en/latest/experiment-templates.mdx) covers the treatments, CLI, guided practice, trading desk, matrix displays, and opt-in operator debugging. The debug panel can expose prompts and raw replies. Keep it private.

## Scope and limits

The live host runs locally on loopback in one FastAPI process with SQLite, one automatic participant worker, and a separate deadline worker. Hosted coopr multiplayer delivery is outside this PR. The Humanize adapter rejects live observations and wall-clock scheduling it cannot enforce. Rosters are fixed, readiness and feedback barriers can wait indefinitely, and tutorial admission has limits. Each template implements the documented treatment. Check its assumptions before using it to replicate a particular study.

## Validation

The following results come from separate runs at different stages of the PR. The counts overlap.

| Coverage | Reported result |
| --- | --- |
| Authoring CLI | 4 passed. A five-round rehearsal completed 20 items without model calls. |
| Matrix presentation and interaction | 31 passed, including desktop/mobile play, isolation, resume, literal messages, scores, and prompt handoff |
| Updated matrix rehearsals and round trips | 10 passed |
| Earlier workflow and shared-state suites | 985 passed / 103 skipped and 735 passed / 52 skipped respectively. PostgreSQL cases require an external service. |
| Earlier opt-in browser and ranking tests | 103 browser tests and 9 ranking tests passed |
| Earlier packaging checks | Package builds passed on Linux, macOS, and Windows with Python 3.10–3.13. |

At `5ad833731`, the three ultimatum rehearsals and the unequal-rationing resource case passed with zero model calls. The stateful-template test module passed all 18 tests. A fresh wheel build at that revision contained all 59 templates with 485 rehearsal cases and one tutorial. Each packaged JSON file matched its source byte for byte.

The [initial coopr integration job](https://github.com/expectedparrot/edsl/actions/runs/48015266727/job/147302686964) failed during checkout of the `macaw/ep-agent` submodule, before exercising EDSL. These focused results don't establish full CI status.
