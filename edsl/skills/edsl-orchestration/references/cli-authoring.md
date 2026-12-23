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

## Wait for human arrival before starting

After building an experiment and choosing its human/automatic seats, add a
readiness stage to a new saved definition:

```sh
ep orchestration add-readiness --file experiment.json --name arrival --output ready.json
ep orchestration explain --file ready.json --output ready.html
```

Every human acknowledges **Ready** before any original starting step opens.
Automatic seats receive no readiness assignment and make no readiness model call.
The command materializes ordinary survey steps, all-assigned completion rules,
and dependencies in the saved experiment. Its JSON receipt lists the readiness
steps, their participants, and the original roots they gate. The walkthrough
therefore shows the entire mechanism; the host needs no new runtime capability.
Use `--text` to customize the acknowledgement instructions. Existing output files,
step-name collisions, and definitions with no human participants are rejected.

This is a run-wide barrier, including across groups. It has no automatic timeout
or dropout rule: an absent human leaves the original tasks blocked. Existing
relative deadlines and releases retain their offsets and anchors, which cannot
start before readiness. The original questions, payoffs, state operations,
information visibility, and participant history are preserved. Added steps count
toward hosted admission limits and require answers in scripted rehearsals.

Apply this after finalizing the roster and execution plan. If either changes,
rebuild from the original definition and add readiness again. The saved gates
describe the human assignments at construction time; they are ordinary data, not
a dynamic rule that follows subsequent executor edits. `add-readiness` is also
allowed in local `author batch` recipes.

Generate presentation sidecars after adding readiness. The market preset emits
version 2 when it includes plain acknowledgement steps; its renderer shows those
questions and waiting receipts before revealing any market account panel. Existing
market-only definitions continue to use presentation version 1. Hosts must support
version 2 to serve that combination.

## Native steps and payoffs

For a deterministic partner or administrative step, repeat `--scripted-answer`
with typed JSON values. These fixed answers apply to every step assigned to that
participant; they do not call a model or execute source code. Use compatible
question names and allowed answers across those steps. Scripted answers cannot
be combined with `--model`/`--service`.

```sh
ep orchestration author participant draft.json --name Settler \
  --instruction 'Apply the declared settlement.' --scripted-answer 'settle="Settle"'
```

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

Assign a subset of a group using declared traits:

```sh
ep orchestration author participant draft.json --name Employer1 --group market-1 \
  --instruction "Make a sealed offer." --trait 'job="employer"'
ep orchestration author step draft.json --name offers --group market-1 \
  --where 'job="employer"' --survey offers.ep --private
```

`--where TRAIT=JSON` compiles to the native exact-trait participant selector.
Repeat it to require all filters. It requires `--group`, cannot be combined with
`--participant`, and fails if nobody matches. Custom traits use `--trait`;
`role` and `group` remain reserved. Null filters are rejected because native
selector lookup treats missing traits as null. Rehearsal assignment checks,
state input bindings and matrix player selection use the same selected roster.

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
| `participant` | Current participant name inside `map_answers` |
| `winners("step","question",target)` | Names of all participants tied for closest answer to target |
| `get_item([0,1,2,4], index)` | Index into a literal cost or payoff schedule |
| `get_item({"A":10,"B":8}, participant)` | Lookup a participant-specific constant |
| `order_statistic(values, 2, "largest")` | Second-highest value; positive 1-based rank, `largest` or `smallest` |
| `true`, `false`, `null`, `[1,2,3]`, `{"A":10}` | JSON literals, literal lists and maps |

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

## Recalled experience

`author step --history earlier:question` selects a participant's own committed
question/answer for recall. Repeat the flag for more selections. The model receives
this frozen history in its prompt. The generic browser form shows the current
question first and places previous decisions in a collapsible scroll box, with
original options and timeout attribution preserved. It does not fetch other
participants' responses or unselected answers. Existing runs without separately
saved question stems retain their original combined text.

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

For a state-dependent menu, keep its question options as a template such as
`{{ shared_state.ledger.available_choices }}`. `case-answer` stores the proposed
literal reply and reports that question in `answer_validation.deferred_questions`.
It cannot know the available choices until preceding responses have changed state.
The rehearsal renders the question and validates the reply against that exact menu.
Dynamic rank options, matrix rows and templated option labels follow the same rule.
Static questions in the same survey still validate immediately; nonfinite data is
always rejected. Use `case-reject` to test unavailable choices. Saving a case answer
does not establish that it is valid at runtime: execute `author rehearse`.

## Conditional steps and response limits

Dynamic limits use the same notation as payoffs. They are evaluated from accepted
answers, displayed on the form, and enforced on submission:

```sh
ep orchestration author step draft.json --name return --participant Trustee --survey return.ep \
  --after send --bound returned 0 '3*answer("send","sent")'
```

Add `--when 'answer("send","sent") >= 1'` when the protocol skips the return
step for smaller transfers. Conditions must produce a boolean; their source steps
must be declared prerequisites. `--after STEP` requires completed work;
`--after-settled STEP` also accepts a skipped step and supports joining branches.
For `--after STEP --when EXPRESSION`, the compiler checks that STEP completed
successfully before evaluating the expression. A skipped predecessor therefore
skips a continuation without trying to read its absent answer. Use
`--after-settled` explicitly when a join must proceed after skipping.
The walkthrough displays conditions and dynamic limits in the map and inspector.

Verify both accepted and rejected responses, the bounds actually shown, and
skipped branches:

```sh
ep orchestration author case-reject draft.json --case send-four --step return --participant Trustee \
  --answers '{"returned":13}'
ep orchestration author case-check draft.json --case send-four --step return --participant Trustee \
  --bound returned max_value 12 --expect-text 'Received 4' --forbid-text 'Other group'
ep orchestration author case-check draft.json --case zero --step return --participant Trustee --status skipped
```

A rejection attempt precedes the valid `case-answer`; it must fail without
advancing the run. Optional `--error-contains` checks the rejection reason. Do not
supply a valid response for a skipped assignment. Checks reject participants who
are not assigned to the named step. Text checks cover the rendered question text;
they are not a comprehensive information-access audit.

## Reproducible lottery draws

```sh
ep orchestration author init --name 'Lottery choices' --seed private-study-seed --output draft.json
# After creating the choose step:
ep orchestration author derive draft.json --name outcome \
  --field 'paid_question=seeded_integer(1,2,"payment-question","choose")' \
  --field 'ticket=seeded_integer(1,100,"outcome-draw","choose")'
```

`seeded_integer(low, high, key, step, ...)` includes both integer endpoints.
`seeded_uniform(low, high, key, step, ...)` provides a continuous draw with a
strictly higher upper bound. Bounds are literal numbers. Every draw must name at
least one prerequisite step; its result becomes available only after those steps
settle. Feedback referencing the draw must depend on the same prerequisites.
The CLI rejects unknown steps and the walkthrough shows draw dependencies.

Distinct keys identify distinct draws; use group/round-specific keys for repeated
experiments. Reusing a seed and key intentionally replays the same value,
independent of answers. `--seed` is stored in investigator-side experiment data,
not participant snapshots. Demo seeds are reproducibility examples; use a private
study seed for fieldwork and protect the full definition/command receipts.

## Structured responses and practice checks

Attach contracts to an existing step's survey. Rows, options, targets and budgets
come from the saved question, avoiding a second conflicting definition:

```sh
ep orchestration author contract draft.json --step bids --question bids --kind choice-table --monotone
ep orchestration author contract draft.json --step allocate --question allocation --kind allocation-vector --whole-numbers
ep orchestration author contract draft.json --step practice --kind answer-key \
  --answer-json 'ready="Ready"' --feedback 'ready=Review the payment rule and try again.'
```

`choice-table` and `strategy-table` require matrix questions. `--monotone` means
that later rows cannot move backward through the displayed option order. For
nonincreasing marginal bids, list options from high to low. An `allocation-vector`
uses the budget question's targets and total; a strict question requires the exact
total, a permissive question permits a smaller total. `--whole-numbers` disallows
fractional allocations. `answer-key` checks expected question answers and provides
retry guidance. These contracts are enforced by the runtime, not just described
in question wording. The walkthrough displays them beside the affected step.

`case-answer --answer-json` accepts canonical matrix and budget mappings and uses
the same normalization and contracts as live submissions. `case-reject` exercises
failed contracts before the valid response, confirming the form remains open.

Current gaps: CLI authoring does not yet cover all state-machine or repeat-block
capabilities of the runtime.
Do not assume template coverage means incremental authoring coverage.

## Verify exactly which own decisions were recalled

Select history with repeated `author step --history SOURCE:QUESTION` flags.
Selections recall only the recipient's own completed answers; unassigned or
skipped source work contributes no history. Assert the resulting sequence with:

```sh
ep orchestration author case-history draft.json --case reject-then-accept \
  --step counteroffer --participant B --entry respond decision '"Reject"'
ep orchestration author case-history draft.json --case reject-then-accept \
  --step first-offer --participant A --empty
```

Repeat `--entry SOURCE_STEP QUESTION ANSWER_JSON` in recall order. The expectation
is exact: extra, missing, reordered or different recalled answers fail the
rehearsal. Numeric 1 and 1.0 compare equal; boolean true does not equal 1.
`--empty` explicitly expects no entries and cannot be combined with `--entry`.
The target must complete; a skipped, unrendered target cannot satisfy `--empty`.
Sources must be ancestor steps assigned to the recipient, with known questions.

The check reads frozen opening history and compares source step, question name
and answer. Runtime item IDs and rendered question text are excluded from this
comparison; use `case-check --expect-text/--forbid-text` for rendered prose.
Receipts report `history_checks`. This is an assertion about supplied context,
not proof that an LLM uses or understands that context.

## State gates, completion policies and fixed clock periods

A state gate tests a bound machine's declared completion predicate before opening
work. It does **not** cancel assignments that already opened. Use a completion
policy when one accepted response should supersede remaining assignments on the
same step:

```sh
ep orchestration author state-gate draft.json --step price-2 \
  --state auction --machine ledger --scope group-1/round-1 --when open
ep orchestration author completion draft.json --step price-2 \
  --kind first-match --question decision --equals '"Buy"'
# Other policies: --kind all-assigned, or --kind quorum --count 2.
```

`--when complete` reverses the state gate. Existing answer conditions are combined
with the gate. With `--after`, predecessors must still complete; use
`--after-settled` for predecessors that may be skipped. Completion defaults to
all assigned participants. First-match finishes after a matching response, or
when everyone responds without matching; uncommitted remaining assignments are
superseded. Quorum counts cannot exceed the selected participants.

Configure releases and deadlines on an existing step with native clock metadata:

```sh
ep orchestration author timing draft.json --step price-2 --anchor-step ready \
  --release-after 5 --deadline-after 10 --on-expiry answer \
  --answer-json 'decision="Drop"'
```

Both offsets are seconds after the anchor step **settles**. A common all-assigned
Ready step therefore starts the same clock for every bidder. Early replies do not
accelerate scheduled release. A release requires an ancestor anchor; an unanchored
deadline instead runs from each item's opening. Offsets are bounded by 86400
seconds, releases include zero, and a deadline must be later than a release with
the same anchor. `--on-expiry skip` is the default. Automatic answers must cover
all questions and pass question/contract validation. Dynamic answer bounds cannot
be used with automatic answers. Timing and completion declarations cannot be
silently overwritten; rebuild the recipe for another treatment.

Deadline defaults are system actions, not participant decisions. The runtime uses
server acceptance time, persists absolute deadlines, and catches up overdue work
when a run resumes. Configuration does not pause clocks during disconnects.

## Rehearse time explicitly without sleeping

Insert clock advances among declared case answers:

```sh
ep orchestration author case-answer draft.json --case silence \
  --step ready --participant A --answer ready=Ready
# Add every other required Ready response before advancing.
ep orchestration author case-advance draft.json --case silence --seconds 10
ep orchestration author case-check draft.json --case silence \
  --step price-2 --participant A --expect-answers '{"decision":"Drop"}' \
  --response-source timeout
```

A case containing an advance, or an experiment containing a deadline or scheduled
release, uses a context-local simulated clock from the start of the run. The clock starts at 2000-01-01 UTC, advances only where declared, and
never changes host time. Each advance occurs after the earlier declared responses;
it calls the normal release/expiry machinery. It is not a waiting retry loop.
Rehearsals that lack a needed advance fail rather than silently accelerating time.
Advances after completion and stale/unused responses also fail. Timed cases without
advances keep that clock fixed, so fast or slow machines produce the same scripted
choices. Untimed cases without advances retain their ordinary clock behavior. To test an idle Ready stage, place
an advance before its responses; no anchored timer should start during that idle.

`case-check --response-source submitted` distinguishes submitted answers from
expiry answers without claiming whether a human or model supplied them.
`--expect-answers` compares the complete answer object. Existing `case-event`
checks also work for automatic answers: they inspect the exact durable write event,
including its execution identity and rejection reason. `case-view`, `case-history`
and `case-state` remain available for timed paths. Receipts include `clock`,
`time_advances` and `elapsed_seconds`; the simulated timestamps are test evidence,
not observed participant response times.

## Repeated blocks and saved state definitions

Draft state reads and writes reference the resource saved by `author state`. Each
resource definition is stored once instead of being copied into every binding.
The compiler resolves these document-local references and still accepts older
drafts with inline definitions. Unknown, malformed and duplicate references fail
compilation. Editing the original machine file after binding does not change the
saved draft resource. Compiled experiment semantics and fingerprint checks remain
unchanged.

Dependency checks traverse shared predecessors once. Parallel task chains joined
at repeated block barriers therefore do not enumerate every possible path. This
also avoids recursion-depth limits in long chains. Batches still validate and save
every successful command separately and retain numbered failure receipts.

For fresh model interviews, explicitly recall earlier instructions when they remain
part of the information treatment. For example, add `--history ready:ready` to each
timed task. If a participant first chose a payment scheme, also recall that own
choice with `--history compensation:scheme`. A previous browser page or successful
Ready submission does not by itself put those rules into a later model prompt.
Verify actual saved prompts as well as the question text and participant views.

## Observe changing state beside an open form

Bind state reads before declaring a live observation:

```sh
ep orchestration author observe draft.json --step trade --target ledger \
  --title 'Current market' --text-file market-observation.txt
```

`--text` accepts an inline template instead; use exactly one text source. The CLI
copies file contents into the draft. Repeat `--target` for distinct, unambiguous
read targets. Templates may use `shared_state` and `participant` only. Put changing
state text in this panel, keeping the survey's questions/options stable; authoring
rejects shared-state templates in those frozen questions.

This uses the native version-1 observation contract. The browser refreshes the
panel without replacing in-progress answers. Model questions receive the observed
text too. Each displayed observation has an identity: the accepted response keeps
the observation used, while the state command applies against current state under
`latest_state`. It does not lock the market at an old quote. Machine guards must
still enforce stock, cash, order validity and any limits on acceptance. Observation
updates do not expose fields outside the machine's declared participant view.

Check both the opening view and the observation recorded with an action:

```sh
ep orchestration author case-view draft.json --case crossing --step trade \
  --participant buyer --machine ledger --equals '{"best_ask":null}'
ep orchestration author case-view draft.json --case crossing --step trade \
  --participant buyer --machine ledger --at submission --equals '{"best_ask":40}'
```

The default `--at opening` checks the frozen form context. `--at submission`
requires a declared live observation and checks its exact participant view,
including absence of additional fields. This is the snapshot backing the recorded
display, not the state after the command or a guarantee that the market could not
change between display and submission. Rehearsals observe immediately before each
declared response; testing deliberately stale observations requires a live client.

Workflow expressions accept `==`, `!=`, `<`, `<=`, `>` and `>=`, plus `not`,
`and` and `or`. Boolean operators return booleans and short-circuit their operands.
For example, `answer("trade", "action") != "Finish"` can control a subsequent
step. These compile to ordinary serialized expressions; they do not run Python.
Use explicit conjunctions such as `0 <= x and x < 10` instead of chained comparisons
(substitute a declared `answer(...)` or other supported expression for `x`).

## Inspect model context before a run

```sh
ep orchestration context --file experiment.json
ep orchestration context --file experiment.json --step offer
```

The JSON report distinguishes each question's declared survey memory, the step's
own participant history, state reads and live observation targets. Later questions
without earlier-question memory appear in `review_items`. These are advisory:
independent questions or explicit piping can be intentional. The command does not
render participant-specific prompts or call a model, and a state read alone does
not expose every field in that read to each model call.

For a wage question that needs the instructions and education displayed with an
earlier offer question, use `ep surveys set-memory offer.ep --target wage=offer`
before attaching the survey to the draft. Rebuild, inspect context again, and
verify actual saved model prompts for the relevant state and participant. A human
seeing both questions on one page does not imply that the second model call sees
the first question or answer.

## Read a large workflow

`ep orchestration explain --file experiment.json --output walkthrough.html`
adds a compact overview when a large dependency graph has enough serial chains
to fold. Chains preserve exact assignments; forks and joins remain visible.
A chain is a structural shortcut, not a claim that its questions, conditions or
state effects are identical. Levels describe prerequisites, not elapsed time.

Select a chain to list its members, then select a member to inspect its full
question, condition and state operations. Expand **Complete decision and state
ledger** for every original node and dependency. Small or uncompressible graphs
keep the ordinary ledger. Reports remain offline and do not change definitions.

## Participant tables and shorter control labels

Build tables from fields already present in a step's participant view. Use
`view-table` for frozen decision/feedback information, or `observe-table` after
`observe` for a recorded live panel. The two modes cannot be mixed on one step.

```bash
ep orchestration author observe-table draft.json --step trade --name account --title "Your account" --target ledger --field 'cash=Cash (tokens)' --field 'inventory=Units'
ep orchestration author observe-table draft.json --step trade --name asks --title "Open asks" --target ledger --rows asks --column id=Order --column price=Price --empty-text "No asks"
ep orchestration author observe-table draft.json --step trade --name own-trades --title "Your trades" --target ledger --rows your_trades --column side=Action --column price=Price --announce-new-rows --collapsed
ep orchestration author view-table draft.json --step feedback --name account --title "Your account" --target ledger --field cash=Cash --field inventory=Units
ep orchestration author question-display draft.json --step trade --question action --label "Order type" --details-title "Trading rules" --collapsed
```

Fields and column labels are literal strings. `--rows` names a sequence in the
view; `--column '.=Price'` displays scalar rows. Top-level fields outside the
participant view are rejected at authoring/build time; row shapes must also be
valid when the view is evaluated. Tables do not access raw state or other actors.

The exact displayed cells enter model prompts and saved participant recall.
Frozen tables use the opening snapshot. Live tables use the observation retained
with the accepted submission. Neither display reserves a quote or changes how a
command applies to current state. Live updates retain form input and focus.

`--collapsed` places optional table detail below decision controls. Full cells are
still supplied to models. Use `--announce-new-rows` for append-only chronological
records, with the same table name across successive decisions. The browser reports
appended rows; on reconnect it labels the last row as the latest recorded entry.
An empty/reset list clears the prior notice. Announcements are presentation of the
recorded rows, not a separate economic event or proof of payment delivery.

`question-display` preserves the full original question and model prompt. The
browser shows an explicit short label and expandable instructions, initially open
unless `--collapsed` is specified. Keep essential current information visible:
for example role, private value, period and action number. This changes presentation
and salience, so record it when comparing experimental treatments.

## Repeat construction commands without Python

`author batch --commands commands.jsonl --receipts build/receipts` runs local
argument arrays in one process and saves each command's JSON result. A JSONL entry
can also be a bounded construction block:

```json
{"repeat":"round","over":{"range":[1,4]},"commands":[["surveys","create","--question-type","numerical","--question-name","choice","--question-text","Round @{round.value}. Choose an amount.","--output","@{out}/round-@{round.value}.ep"]]}
```

```bash
ep orchestration author batch --commands commands.jsonl \
  --define 'out="build/demo"' --expand-only build/expanded.jsonl
ep orchestration author batch --commands build/expanded.jsonl \
  --receipts build/receipts
```

Create `build/demo` beforehand. `--expand-only` writes a new file and executes no
commands; it cannot be combined with receipts or `--check-only`. `--check-only`
checks expansion and the local-command allowlist without writing files. Neither
mode validates every command's flags, file contents or runtime semantics; execution
still applies ordinary native validation. Construction stops at the first failure,
with earlier successful edits preserved. Use a fresh build directory after fixing
an error; batches are not atomic and do not provide resume.

Ranges are integer `[start, stop)`; `over` also accepts a nonempty JSON list, or
`{"binding":"rounds"}` to use a list supplied by `--define 'rounds=[1,2,3]'`.
Every iteration binds `round.value`, one-based `round.index`, `round.previous`
(null in the first iteration), and Boolean `round.first` / `round.last`. Lists may
contain records: `@{round.value.price}` selects a record field. Nested repeats use
distinct binding names. Expansion is bounded to 100,000 visited entries and 16
nested blocks; nothing executes until the selected expansion passes preflight.

For a first-round step without a dependency, use a construction conditional:

```json
{"if":"round.first","then":[["orchestration","author","step","@{draft}","--name","r@{round.value}","--participant","Player1","--survey","@{out}/choice.ep"]],"else":[["orchestration","author","step","@{draft}","--name","r@{round.value}","--participant","Player1","--survey","@{out}/choice.ep","--after","r@{round.previous}"]]}
```

Place that entry inside the repeat's `commands`. The `if` value must name a Boolean
binding; only its selected branch expands. There are no arbitrary expressions,
file includes, environment reads or code evaluation. Substitution is a single pass:
strings stay literal, other values become JSON text, and `@@{name}` escapes a
literal placeholder when bindings are active. Jinja `{{ participant.name }}` is
untouched. Legacy flat argument arrays without bindings are unchanged.

This repeats *construction*. It materializes ordinary workflow steps, dependencies,
scopes, conditions and histories in the saved experiment. It does not add a runtime
loop, infer prior-round memory, or change stop/timeout conditions. Use normal
`author step --when`, state guards and explicit dependencies for those decisions.
Inspect the expanded commands, validate the experiment and rehearse the resulting
paths. Existing runtime `RepeatBlock` metadata is a separate authoring capability.
