# Build experiments incrementally

Discover this experimental command group with `ep orchestration author --help`.
Each edit saves a data-only draft atomically; `author build` validates and compiles
it to a portable experiment. No callbacks or Python evaluation are embedded.

## Template exploration

```sh
ep orchestration templates describe public-goods
ep orchestration templates build public-goods --set rounds=3 --set players=4 --output experiment.json
ep orchestration explain --file experiment.json --output experiment.html
```

`describe` gives parameters (including bounds), information policy, limitations
and rehearsal names without dumping the whole definition. `--set` is repeatable;
strings are literal, and numeric/boolean/array/object values use JSON syntax.
Duplicate keys, unknown names and invalid types fail before writing the output.
The older `--parameters` object remains supported; overlapping keys are rejected.

## Native steps and payoffs

Create surveys with `ep surveys create`, then add participants and steps:

```sh
ep orchestration author init --name 'Allocation' --output draft.json
ep orchestration author participant draft.json --name Dictator --instruction 'Choose a transfer.'
ep orchestration author participant draft.json --name Recipient --instruction 'Receive the transfer.'
ep orchestration author step draft.json --name allocate --participant Dictator --survey allocate.ep
ep orchestration author derive draft.json --name outcome \
  --field 'Dictator=10-answer("allocate","transfer")' \
  --field 'Recipient=answer("allocate","transfer")'
```

Supply a complete survey before assigning it. Derived expressions use a small
notation that compiles to native WorkflowExpression objects. Supported notation:

| Syntax | Meaning |
| --- | --- |
| `answer("step","question")` | A single submitted answer |
| `answers("step","question")` | All submitted answers to that question |
| `+`, `-`, `*`, `/`, `==`, `<=`, `>=` | Arithmetic and comparisons |
| `sum`, `mean`, `median`, `minimum`, `maximum`, `range`, `abs` | Numeric summaries |
| `if_else(condition, yes, no)` | Conditional outcome |
| `count_value(values, value)`, `all_equal(values)` | Choice summaries |
| `length(values)`, `contains(values, value)` | Collection operations |
| `map_answers("step","question", formula)` | Payoffs keyed by participant; `value` is that participant's answer |

For public goods, for example:

```sh
ep orchestration author derive draft.json --name outcome \
  --field 'payoffs=map_answers("contribute","contribution",10-value+2*sum(answers("contribute","contribution"))/4)'
```

Source steps/questions must exist. Literal strings must be quoted inside formulas.
There are no arbitrary calls, attribute access, imports, or Python execution.
The HTML walkthrough shows these formulas beside their dependency names.

`author step --private` keeps that step's submissions private. A feedback question
may explicitly project its recipient's keyed payoff using
`{{ workflow.derived['outcome']['payoffs'][participant.name] }}`. This does not
grant access to the whole payoff map or to other people's decisions.

`author step --view round=choose --after choose` declares a participant-relative
view of visible completed submissions. It exposes
`workflow.participant_views.round.self_response` and `peer_responses`; it does not
bypass source visibility. Use this for result feedback after simultaneous choices.

## Matrix games

`author matrix` takes one decision step assigned to two players and a dependent
feedback step. Player order is lexicographic by participant name (e.g. Player1,
Player2). Both choose before feedback can become ready.

```sh
ep orchestration author matrix draft.json --name outcome --decision choose --feedback feedback \
  --cell Opera Opera 3 2 --cell Opera Football 0 0 \
  --cell Football Opera 0 0 --cell Football Football 2 3
```

`author matrix-round` remains the command for sequential commit/reply/message
games. Use `ep orchestration matrix-presentation` to export the browser payoff
table and result bindings for either form.

`author matrix` does not automatically reveal the joint outcome. Add
`--reveal-outcome` only when the protocol releases both actions and payoffs.
Write the corresponding feedback question for LLM participants too: presentation
metadata affects the browser, not the model's prompt.

## Typed rehearsals

```sh
ep orchestration author case-answer draft.json --case half --step allocate --participant Dictator --answer-json transfer=5
ep orchestration author case-answer draft.json --case half --step feedback --participant Dictator \
  --answer acknowledge=Continue --expect-derived outcome.Dictator=5
ep orchestration author build draft.json --output experiment.json
ep orchestration author rehearse draft.json --output rehearsal/
```

Declare a response for every assignment before rehearsing. `--answer` is literal
text; `--answer-json` preserves numbers, lists and mappings. `--expect-derived`
compares an entire field exactly. `--expect-payoff OUTCOME NUMBER` accumulates
expectations for participant-keyed payoff fields; provide all participants.
Rehearsals make no model calls and preserve run evidence in the output directory.

Current gaps: CLI authoring does not yet cover all branching, state-machine,
repeat-block, timed-step or response-contract capabilities of the runtime.
Do not assume template coverage means incremental authoring coverage.
