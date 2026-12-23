# How does one person's answer become another person's question?

Give Alice ten tokens. Ask her how many she wants to offer Bob. She offers four.

Bob sees this question.

> You were offered 4 of 10 tokens. Rejecting gives both players zero.

He can accept, in which case Alice keeps six and Bob gets four. He can also reject, in which case they both get zero. Economists call this the *ultimatum game*.

If you work on EDSL, you probably know how to write both questions already. Here's the interesting part. **Who put the 4 in Bob's question?**

You could write a few lines of Python to run Alice's survey, pull the offer out of her results, construct Bob's survey, run it, and divide the tokens. That would work. Now imagine a colleague asks you to send them the experiment. What do you send?

If you send the two surveys, your colleague still needs your Python. It contains the rules about who moves first, which answer Bob gets to see, and what happens to the money. If you send the script too, your colleague has to read it to discover those rules. And if they want Bob to play in a browser while a model plays Alice, they'll need to figure out which parts of your script to change.

[PR #2915](https://github.com/expectedparrot/edsl/pull/2915) puts those rules in the experiment you can save and send. Let's find the 4 in that file. Then we'll change who plays Bob and see how much of the file has to change.

## Open the experiment before anybody plays

Use the PR's version of `ep` in a fresh working directory. Everything we'll run here works without model calls.

```sh
ep orchestration templates build ultimatum --parameters '{"rounds":1}' --output one.json
```

Open `one.json` and find the question named `accept`. The saved question reads as follows.

```jinja
You were offered {{ workflow.answers['g1-r1-offer']['offer'] }} of 10 tokens. Rejecting gives both players zero.
```

The **10** is already there. The **4** isn't. The file tells us how to find it later.

That distinction gives us two useful times to think about.

- **At build time**, the researcher chooses the endowment, groups, and rounds. The template expands into a concrete experiment. Group 1, round 1 now has a step named `g1-r1-offer`. Its numerical question accepts offers from 0 through 10.
- **At run time**, somebody answers that question. Once the offer is committed, the workflow can render Bob's question. The first key identifies the step. The second key identifies the question within its survey. Every round can reuse the question name `offer` because the step name distinguishes the rounds.

Try changing the endowment to 20. Both the numerical upper bound and Bob's text should change. Now try imagining an offer of seven. Nothing in the saved definition needs to change.

In [templates.py](https://github.com/expectedparrot/edsl/blob/5ad83373148e551095afd4d3bc2bc570234e3df3/edsl/workflows/templates.py), `ExperimentTemplate.expand` checks parameters and constraints, expands the template, constructs a `WorkflowExperiment` with `from_dict`, and validates it. It records the template fingerprint and resolved parameters in the experiment metadata. By the time play begins, the runtime has ordinary EDSL objects. It needs no special branch for ultimatum bargaining.

## Three steps, four pieces of work

A survey tells EDSL what to ask. A workflow step wraps a survey with rules about who gets it and when. In our file, `workflow.steps` has three entries. For readability, drop the common `g1-r1-` prefix.

| Step | Who gets it? | What has to happen first? | Answer |
| --- | --- | --- | --- |
| offer | Alice, the proposer | Nothing in round one | A number |
| respond | Bob, the responder | The offer is complete | Accept or Reject |
| feedback | Both players | The response is complete | Continue |

Why ask a question whose only answer is Continue?

Imagine Alice is quick. She reads her payoff, clicks Continue, and wants to make her next offer. Bob is still reading. Should she be able to go ahead?

This template says she should wait. The feedback step creates **two work items**, one for each player. Each item records one participant's encounter with a survey. With the `all_assigned` completion rule, both items must finish before the next offer becomes available. Refreshing the page can't stand in for Bob pressing Continue.

```text
Alice   offer 4 ───┐                  ┌── read 0, Continue ──┐
                   └── Bob rejects ───┤                      ├── next offer
Bob                                   └── read 0, Continue ──┘
```

Count the items. One offer, one response, two acknowledgements. We'll use that count as a prediction in a minute.

There are three separate questions to ask when reviewing the handoff to Bob.

1. **Is it his turn?** The response step's `after` dependency makes him wait for the offer.
2. **May he read this answer?** The offer's `output_visibility` grants access within its group. A dependency alone doesn't grant access.
3. **What will he actually read?** The reference in his survey selects the offer and puts it into a sentence. An answer can be available to the workflow without appearing in every player's prompt.

You can inspect those declarations in [ultimatum.json](https://github.com/expectedparrot/edsl/blob/5ad83373148e551095afd4d3bc2bc570234e3df3/edsl/workflows/template_data/ultimatum.json). Start with the small expanded file. The loops in the template are there to produce more copies of the pattern you just saw.

## How much does a payoff tell you?

Suppose we open Bob's saved feedback item and find this.

> Round 1 results. Your payoff is 0 tokens. Continue when ready.

Did Bob reject Alice's offer?

Take a moment before reading the last row.

| Rehearsal | Offer | Bob's choice | Alice gets | Bob gets |
| --- | ---: | --- | ---: | ---: |
| accept | 4 | Accept | 6 | 4 |
| reject | 4 | Reject | 0 | 0 |
| zero-offer | 0 | Accept | 10 | 0 |

The last two rows generate the same feedback for Bob. They describe very different decisions.

The payoff calculation lives in `workflow.derived_values`. A **derived value** is a result EDSL can compute from facts it already has. Here the offer and the response determine a pair of numbers. You can read the serialized expression as this little piece of pseudocode.

```text
if response == "Accept":
    outcome = {proposer: 10 - offer, responder: offer}
else:
    outcome = {proposer: 0, responder: 0}
```

Both players get the same feedback survey. One lookup picks the appropriate number for each.

```jinja
Round 1 results. Your payoff is {{ workflow.derived['g1-r1-outcome'][participant.role] }} tokens. Continue when ready.
```

This is why a useful experiment record keeps the submission, the calculated outcome, and the question each participant actually saw. Each answers a different research question. To study rejection rates, use Bob's choice. To study earnings, use the outcome. To understand what the next decision looked like to a player, inspect that player's rendered question and selected history.

## Play all three games in a few seconds

The table above doubles as a set of executable examples. Run the template's rehearsals.

```sh
ep orchestration templates rehearse ultimatum --output games
```

This command reads the template again. It doesn't consume our one-round file. The default is **two rounds**, so expect eight completed work items in each case. Check `data.rehearsals` in the JSON receipt. Each case reports eight items, four checks, and zero model calls.

There's a small trap here. The `reject` case reports `rejected_responses: 0`. Bob chose Reject, a perfectly valid answer. That counter measures submissions the software refused.

A rehearsal supplies recorded decisions to [LiveWorkflow](https://github.com/expectedparrot/edsl/blob/5ad83373148e551095afd4d3bc2bc570234e3df3/edsl/workflows/live.py). The same coordinator used for live play decides which work is ready and processes the submissions. The case checks the resulting feedback and derived outcomes. A successful rehearsal tells us what the mechanism does given these decisions. It tells us nothing about how often a human or a model would choose Reject.

Now inspect the actual handoff.

```sh
ep orchestration check-item games/reject --step g1-r1-respond --participant group-1-responder
ep orchestration check-item games/reject --step g1-r2-offer --participant group-1-proposer
```

The first item's `data.questions.accept` is the sentence we started with. There's the 4.

The second item is more interesting. It's Alice's next decision. In `data.participant_history` you'll find her earlier offer of four and her feedback showing zero. You won't find a copy of Bob's answer sheet. Alice can infer that he rejected her offer. **What a participant can infer and what the experiment explicitly discloses are different things.** That's worth checking whenever a change touches rendering or memory.

## Give Bob's seat to a model

We can now ask exactly what it means to run the same experiment with different participants. Build it twice, using the same default parameters.

```sh
ep orchestration templates build ultimatum --output humans.json
ep orchestration templates build ultimatum --ai-players 1 --model gpt-4.1-mini --service openai --output mixed.json
ep orchestration validate --file mixed.json
```

Here's a quick check with the Python standard library.

```python
import json
from pathlib import Path

humans = json.loads(Path("humans.json").read_text())
mixed = json.loads(Path("mixed.json").read_text())
assert humans["workflow"] == mixed["workflow"]
for binding in mixed["execution_plan"]["bindings"]:
    print(binding["selector"]["traits"], binding["executor"]["kind"])
```

The proposer is human. The responder is an LLM. The entire workflow compares equal.

The **execution plan** maps participants to the machinery that obtains their answers. For this template, assigning the last seat to a model puts it in Bob's chair. Always inspect the bindings when switching templates. A seat number has no universal experimental meaning.

A browser participant clicks an option. A model receives a prompt and returns a reply that EDSL has to interpret. Those paths have different failure modes. They converge on the same decision contract, turn order, and payoff calculation. Serving the mixed file can incur real model calls. Building and validating it didn't call the model.

The distinction matters for experimental design. Switching Bob to a model changes who decides. Showing Alice both payoffs changes what she can learn. The first belongs in the execution plan. The second belongs in the experiment definition, even if it looks like a tiny UI change.

## When does an experiment need shared state?

Look at `states` in `one.json`. It's an empty list.

Alice and Bob interact, yet their game needs no shared-state machine. We can compute both payoffs from completed answers. Now give four people access to a renewable resource. Their choices change what will be available tomorrow.

Try the catalog's unequal-rationing case.

```sh
ep orchestration templates rehearse common-pool-resource --case unequal-rationing --output pool
```

There are 40 units in the pool. The four players privately request 20, 10, 10, and 10. If we fill each request as it arrives, the last player could get nothing. We've accidentally turned the experiment into a race.

The rule in [common-pool-resource.json](https://github.com/expectedparrot/edsl/blob/5ad83373148e551095afd4d3bc2bc570234e3df3/edsl/workflows/template_data/common-pool-resource.json) gives everyone the same fraction of their request. Total demand is 50. Multiply each request by 40/50 and the allocations are **16, 8, 8, 8**. All 40 units are gone. Zero stock stays at zero.

Now change the requests to five each. Twenty units remain. Growth at 50% brings the next round's stock to 30. Every player should see 30, even if the computer stops at a particularly inconvenient moment.

The allocation arithmetic could still be a derived value. The reason to use a **shared-state machine** here is that the group has a ledger to update. Settlement must record the allocations, credit earnings, advance the round, and establish the next stock together. Each group has its own ledger. A workflow step can issue a command against that ledger and a later step can read a view of it.

### The most instructive crash in the test suite

Open [test_resource_lost_acknowledgement_recovers_exactly_once](https://github.com/expectedparrot/edsl/blob/5ad83373148e551095afd4d3bc2bc570234e3df3/tests/workflows/test_stateful_templates.py) and look for `lose_ack`. The test lets the state backend do the work and then raises an exception.

```python
def lose_ack(operation):
    real_apply(operation)
    raise RuntimeError("lost acknowledgement")
```

At that instant the ledger says round two, stock 30. The workflow still says the fourth player's item is `committing`. Both records are telling the truth. The ledger applied the operation. The coordinator hasn't received confirmation.

What should restart do? Asking the fourth player again would give them a second decision. Applying a fresh harvest would charge the group twice. Ignoring the unfinished item could leave everyone waiting.

Follow [WorkflowCoordinator](https://github.com/expectedparrot/edsl/blob/5ad83373148e551095afd4d3bc2bc570234e3df3/edsl/workflows/coordinator.py) through three methods.

1. `submit` saves the accepted answer and planned operations before committing their effects.
2. `_commit_submission` applies pending operations, records the acknowledgements, and completes the item. The saved operation carries the identity the backend needs to recognize a retry.
3. `recover` finishes items left in `committing` before scheduling new work.

The test reopens the run. Stock is still 30. Each player has earned ten tokens. The fourth item is complete. All four next-round questions say the resource contains 30. Checking the next question matters. That's where a bookkeeping error would become a different experiment.

## Where to make your next change

Start with the smallest object that can express the difference you want.

| You want to change… | Start here | Check your change by… |
| --- | --- | --- |
| How many tokens Alice divides | Template parameters | Comparing the built offer bounds and Bob's question |
| Whether Bob sees Alice's choice before deciding | Step dependencies, visibility, and survey references | Inspecting Bob's first available work item |
| What a player remembers | Participant history selections | Inspecting the next round's rendered prompt |
| Who supplies Bob's answer | Execution plan | Comparing bindings and asserting workflow equality |
| What the group owns after settlement | Shared-state commands, effects, and views | Replaying a lost acknowledgement and checking the next round |
| How a payoff table looks | Matrix presentation | Comparing both seats and checking what remains hidden before release |

For a new protocol, [the authoring CLI](https://github.com/expectedparrot/edsl/blob/5ad83373148e551095afd4d3bc2bc570234e3df3/docs/en/latest/experiment-templates.mdx#incremental-cli-authoring) lets you assemble saved surveys, roles, dependencies, answer bindings, and scripted cases incrementally. A draft may contain unresolved placeholders. Build is where they have to resolve and pass visibility checks. Both routes produce a `WorkflowExperiment`, so the same inspection and delivery tools apply. The initial authoring commands cover a subset of the template language, including sequential matrix rounds. They don't expose general shared-state machine editing.

The live host in this PR is a local, single-process FastAPI service backed by SQLite. It uses fixed rosters. The ultimatum game's Continue barrier is untimed, so a participant who walks away can hold up the group. A successful scripted run gives you a reason to try the browser journey next. It can't tell you whether a person understood the instructions.

When reviewing a new experiment, pick one answer and follow it all the way to the next person's screen. Who supplied it? When did it become available? Who could see it? What survived a restart? If the saved experiment and the run record let you answer those questions, you can explain what happened to the 4.
