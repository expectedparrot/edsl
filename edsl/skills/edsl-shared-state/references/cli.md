# Shared-state CLI commands

The CLI incrementally builds and operates on native `Machine` JSON files.
Each edit validates the machine and initializes its state before atomically
saving it. These commands construct serializable data; expressions are parsed
with an allowlist and are never evaluated as Python.

```sh
ep state init --name Ledger --output ledger.json
ep state constant ledger.json --name budget --value 10
ep state field ledger.json --name stock --type 'number(minimum=0)' --initial 'constant("budget")'
ep state field ledger.json --name claims --type 'map(text,number(minimum=0))' --initial '{}'
ep state command ledger.json --name take --input actor=text --input 'amount=number(minimum=0)'
ep state effect ledger.json --command take --assert 'not contains(field("claims"),arg("actor"))' duplicate
ep state effect ledger.json --command take --assert 'arg("amount")<=field("stock")' overdraw
ep state effect ledger.json --command take --put claims 'arg("actor")' 'arg("amount")'
ep state effect ledger.json --command take --set stock 'field("stock")-arg("amount")'
ep state view ledger.json --field 'remaining=field("stock")'
ep state complete ledger.json --when 'field("stock")==0'
```

Types include `text`, `boolean`, `number`, `integer`, `choice([...])`,
`optional(TYPE)`, `sequence(TYPE)`, `map(KEY,VALUE)` and
`record({"field":TYPE},allow_extra=false)`. Numeric types accept `minimum` and
`maximum`. Choice types can refer to declared constants, for example
`map(text,choice(constant("bid_grid")))`. Constant values use JSON; initial values and effects accept literals,
lists, objects, arithmetic, comparisons, `and`/`or`/`not`, and native state
constructors such as `field`, `arg`, `constant`, `current`, `local`, `choose`,
`get`, `at`, `values`, `length`, `contains`, `map_items` and `reduce`.
`minimum(a,b)` compares scalar arguments; `sum(sequence)`, `mean(sequence)` and
`maximum(sequence)` summarize a collection. State expressions and workflow
answer expressions have different source namespaces; do not interchange them.

Effects are atomic and **all read the pre-command snapshot**. A later effect
does not see an earlier effect's write. `--when CONDITION` on an effect is a
guard; `--on-close` adds a close effect instead of naming a command. `--append`
adds a sequence entry. `--reject CODE` and `--assert CONDITION CODE` reject the
entire transition without changing state. A command-level `--when` is a native
requirement that yields a no-op if false.

Names cannot be overwritten accidentally. For an edited protocol, rebuild into
a new output path. Current commands do not yet author algorithm capabilities.

## Execute a construction recipe in one process

`ep orchestration author batch` executes ordinary local CLI commands sequentially.
Use JSON Lines containing argument arrays, without the `ep` executable:

```json
["state","init","--name","Ledger","--output","build/ledger.json"]
["state","field","build/ledger.json","--name","stock","--type","number(minimum=0)","--initial","10"]
```

```sh
ep orchestration author batch --commands commands.jsonl --check-only
ep orchestration author batch --commands commands.jsonl --receipts build/receipts
```

Supported commands cover native state construction/inspection/simulation, local
survey construction, experiment authoring/build/rehearse, validate and explain.
Paths resolve from the working directory. Arguments are literal strings; there
is no shell evaluation. Each command still performs its normal validation and
save. Use durable file outputs rather than raw stdout.

The receipt directory must be new. It records numbered argument arrays, stdout
envelopes, stderr, exit codes and timings. The summary forwards command warnings.
The batch stops at the first failed command; earlier successful files remain.
This is not an all-or-nothing transaction or automatic resume. `--check-only`
checks the list shape and supported command prefixes, not future file dependencies.

## Keyed random draws

Native machine `seeded_integer(seed, low, high, scope=..., key=...)` uses an
**exclusive** upper bound. For offers from 0 through 100 inclusive, use:

```text
seeded_integer(constant("seed"),0,101,scope=constant("draw_scope"),key="offer-1")
```

The workflow scoring notation's `seeded_integer(low,high,key,step,...)` instead
includes both endpoints and takes its seed from experiment metadata. These are
different native protocols; do not exchange their argument lists or expected
streams. Machine draws use a versioned, length-prefixed hash with rejection
sampling. Save draw receipts and use distinct scope/key values for independent
rounds. Keep investigator seeds out of participant views.

## Bind a machine to an experiment

After creating a draft and its steps with `ep orchestration author`:

```sh
ep orchestration author state draft.json --name resource --machine ledger=ledger.json
ep orchestration author state-read draft.json --step feedback --state resource --machine ledger --scope group-1
ep orchestration author state-write draft.json --step choose --state resource --machine ledger --scope group-1 \
  --command take --input-trait actor=slot --input-answer amount=amount
ep orchestration author case-state draft.json --case exhausted --state resource --machine ledger --scope group-1 \
  --field stock=0 --field 'claims={"A":3,"B":7}'
```

Use `author participant --trait 'slot="A"'` for a custom participant trait.
`role` and `group` are reserved. The CLI sets `role` to the participant name;
use a custom trait such as `job="player"` for a shared economic role and reference
`current("job")` in machine guards. State-write inputs can come from this step's
answers, participant traits, or literal `--input-json NAME=JSON` values. Machine
definitions are captured at binding time. Reads supply
`{{ shared_state.ledger.remaining }}` to question templates; writes occur after
the accepted response. Scope strings isolate group state.

Check the **exact view captured when a decision opens**, separately from final
machine state:

```sh
ep orchestration author case-view draft.json --case exhausted --step feedback --participant A \
  --machine ledger --equals '{"remaining":0,"total":10}'
```

`case-view` compares the whole selected machine view, including extra keys and
explicit nulls. For an initial belief report, expect `event:null` and
`payoff:null`; for feedback, expect their revealed values. It reads the saved
opening view, not the final machine state, and does not cover subsequent live
observation refreshes. The step must declare a read of that machine. Use it to
check information boundaries even when exposed fields do not appear in the
question text. Rehearsal receipts count these assertions as `view_checks`.

Distinguish two checks: `author case-reject` expects an invalid **response** that
leaves the form available for retry; a valid response may instead cause a
**rejected state transition**, recorded as a business event while the interview
item completes. Check the recorded event explicitly:

```sh
ep orchestration author case-event draft.json --case exhausted --step choose --participant A --status applied
ep orchestration author case-event draft.json --case overdraw --step choose --participant B --status rejected --reason overdraw
```

`case-event` selects the step's first state write by default. Use `--write-index 1`
for its second write. The rehearsal matches the responding item and write identity,
checks the persisted event (including automatic expiry answers), and counts it as `event_checks`.
`--reason` is required for `rejected` and forbidden for `applied` or `noop`.
Use `case-state` as well to verify the unchanged resource after a rejection. A
completed item means the response was processed, not that its state change succeeded.

## Taking a human survey locally

`ep humanize serve-local survey.ep --schema humanize.json` serves a human survey
on this computer the way a respondent sees it, with question scripts, and runs
its shared-state steps against SQLite files in the output directory. Those files
persist between runs, so open several respondents to check how they interact.
`--fresh-state` resets them. Use it to try a leaderboard, quota or market before
deploying. `--state board.ep@v2` runs the survey against another version of a
SharedStateMap package; the survey's commands and inputs must exist in it, and a
store holding state under an older definition is refused, as hosted surveys do. `ep state explore` (below) walks through state step by step instead.

## Local state explorer

```bash
ep state explore
ep state explore --example parallel_booking
ep state explore --example parallel_quota
ep state explore --example parallel_market
ep state explore --example parallel_poll
ep state explore --example second_price_auction
ep state explore --example ultimatum_game
ep state explore --example activity_poll
ep state explore --example crowdfunding
ep state explore --example survey_statistics
ep state explore survey.ep --people people.json
ep state explore jobs.ep
ep state explore results.ep
ep state explore --machine machine.json
```

Use **Export HTML** to save the current path, or write a standalone page from a scripted run. The parallel demos include every choice and both submission orders. Other exports replay the recorded events. Provide answers in `--people` for unscripted surveys. Files include internal state, identifiers and answers.

```bash
ep state explore --example parallel_booking --output booking.html
ep state stress-test --example appointment_booking --simulations 1000 --concurrency 3 --seed 0 --output report.html
```

Stress tests interleave interview events locally, keeping the supplied participants and their answers or demo policies fixed. Each schedule uses the next integer seed. Reproduce one failure with the same inputs and concurrency, its `--seed` and `--simulations 1`. Rejected writes must preserve state. Add `--require-no-rejections` if a rejection itself should fail. Failed checks return exit code 5 and the report in `error.details[0]`. Open the HTML to inspect failed schedules or a passing sample.

In Python use `survey.explore(people=people, output="survey.html")` or `survey.stress_test(people=people, simulations=100, concurrency=3, seed=0, invariants={"stock_floor": lambda event: event["state"]["stock"] >= 0}, output="report.html")`. Custom predicates receive a copy of each write event and must return a boolean. Jobs supports both methods.

Open trusted local files only. The command opens a loopback URL and serves it until Ctrl-C. Use `--no-browser` to get the URL in `data.url` without opening a tab. In Python call `server = survey.explore(open_browser=False)`, visit `server.url` and call `server.close()` when done. Jobs, Results and Machine also have `.explore()`.

In appointment booking, click **Start** on the first respondent card. Choose a slot and confirm. The completed card closes and turns gray. Open the next card to see which slots remain. Select **Changes** to see the reservation, click the earlier confirmation question on the timeline and release the slot instead. Use **Compare** to see how the paths differ. Follow the arrows above the cards to see answers travel to the machine, the command outcome, and values read back into the survey. **Replay** repeats that exchange without submitting anything. **Data flow** traces command inputs, returned views and references in question templates. Select a transfer heading to visit its timeline event. **Last read** shows what was visible to that participant at the time of the read. **Internal** includes private fields. **Run script** plays the remaining demo answers in a bundled example.

The other parallel examples use the same controlled order. In **Parallel Quota**, change the second group to B so both get a place. In **Parallel Market**, set the first order to zero to keep the second quote valid. In **Parallel Poll**, reverse the voting order and compare the final counts.

Select **Bird’s-eye view** and **Run script** to watch the current group of respondents interact with the machine. The moving dot follows a write toward the machine and a read toward the respondent. Select a respondent to open their card. Choose 1×, 2×, 4× or an approximate 20-second run. Groups larger than eight follow the active respondent in pages of eight.

Drag the timeline slider to revisit an event on the selected path. The internal chart uses the machine snapshot at that event. **Visibility** compares the internal fields, the most recent view returned to this respondent in this scope, and the rendered question and choices. A write can change the internal chart before the next read refreshes the survey. Use the rightmost timeline button to return to the latest event.

**Parallel Booking** starts after two respondents have read the same calendar and chosen a slot. Step twice to see the first hold and the second attempt. Reverse **First hold** or change one slot to compare outcomes. The example runs two independent interview cursors against one in-memory machine in a controlled order. It demonstrates stale reads and atomic holds without relying on thread timing.

In **Survey Statistics**, open and answer both questions on the first card, then open the next. The machine counts each respondent ID once per study. The explorer supplies `current.run.elapsed_seconds` from time spent on open, unanswered questions in a visible tab. Scripted runs use labeled sample durations. For file-based rehearsal provide `elapsed_seconds` per participant. Outside the explorer, pass a duration source to `build_survey(seconds=...)`, such as `current.agent.duration_seconds` for previously measured times.

For a survey with state bindings, edit **Participants** or supply a JSON array in execution order. Omit an answer to pause there. Supply displayed choices and use a fixed integer `seed` for repeatable draws.

```json
[
  {"traits": {"role": "proposer", "pair_id": "A", "name": "Jo"}, "answers": {"offer": 25}},
  {"traits": {"role": "responder", "pair_id": "A", "name": "Ali"}, "scenario": {}, "round": 1}
]
```

Each path starts from fresh in-memory state. Jobs default to one interview per distinct agent and scenario index pair, in assignment order. Simulation uses the local machine runtime and runs interviews serially except in the parallel examples. It makes no inference calls and does not reproduce concurrent scheduling, automatic finalization or hosted form rendering. Use Results to inspect saved events in recorded order within each binding. Branches live in the browser tab and disappear on refresh.

## Validation and inspection

```bash
ep state validate --file machine.json
ep state inspect --file machine.json
ep state simulate --file machine.json --transitions transitions.json
ep state check --file machine.json --cases transitions.json --diagram
ep results state --file results.ep
ep results state --file results.ep --binding 0
```

`validate` reports structural validity, required capabilities, and whether the
installed built-in runtime can initialize and render the machine. A definition
may be structurally valid while requiring an unregistered custom algorithm.
`inspect` summarizes fields, commands, views, and capability requirements.

`simulate` accepts a JSON array of transitions. Each element has a command name,
an optional `inputs` object, and optional `current` context:

```json
[
  {"command": "vote", "inputs": {"voter": "Amina", "activity": "hike"}},
  {"command": "vote", "inputs": {"voter": "Boris", "activity": "sailing"}}
]
```

The response includes each event, resulting state, rendered view, and completion
status. Simulation is local and does not create a backend or mutate a saved
Results object.

`check` tries each supplied call at every reached state. Inspect
`data.coverage`, `limits_hit`, `completion_reached`, and `findings`.
The supported coverage values are `exhausted` (for the supplied cases),
`truncated`, and `execution_error`. Use `--invariant VIEW` for a Boolean
state property. Finding traces can be replayed with `state simulate`.
Use `--check-completion` to check that completion remains reachable from
every state in the supplied case domain. Read `completion_check` for the
verdict. A truncated search or an execution error makes it inconclusive.
The check also evaluates result views using each case's participant context.
Include `{"operation": "close"}` in the cases or replay trace to exercise
explicit close effects. Each occurrence represents a fresh request. Read the
`closed` flag to distinguish an accepted close with unchanged fields from
a rejected first close.
Both commands accept `--diagram` for Mermaid source and repeatable
`--project /field/nested_key` to group diagram nodes by state values.

## Versioned packages

`validate`, `inspect` and `simulate` also accept SharedStateMap JSON or a
SharedStateMap `.ep` package. With a package, `--ref` selects a commit, tag or
branch, and the output adds `state_id`, `description`, `machine_name`, the
`definition_hash` that backends pin, and the commit.

```bash
ep state create --machine board.json --state-id blockfall-v1 --description "High scores" --save board.ep
ep state validate --file board.ep
ep state simulate --file board.ep --ref launch --transitions transitions.json
ep state diff board.ep                          # HEAD~1 vs HEAD
ep state diff board.ep --from launch --to HEAD
ep state diff old-machine.json board.ep
```

`create` wraps Machine JSON in a new package and won't overwrite an existing
one. `--name` sets the survey handle (`shared_state.<name>`); the default is the
machine name in snake_case. `diff` lists added, removed and changed constants,
fields, commands and views, which field keys changed, metadata and capability
changes, and whether the definition changed. If the definition changed but the
`state_id` didn't, it adds a note: a backend already holding that state will
refuse the new definition, so use a new `state_id`.

`ep results state` reads the `shared_state` provenance stored with Results. It
returns all bindings by default; `--binding` selects one zero-based binding
index. It does not filter by scope or snapshot type yet. CLI stdout uses the
standard JSON status envelope.

## Discover expression syntax before writing a mechanism

```sh
ep state syntax
ep state syntax --kind reducer
ep state syntax --name get
ep state syntax --name map_items
ep state syntax --name sort_records
```

The catalog derives constructor signatures and supported names from the installed
parser and runtime capabilities. It lists selected executable examples; reducer
entries without an example list availability, not a full keyword schema. Types
and expressions can share names; use `--kind type` to disambiguate `record`.

`get(mapping,key,default)` looks up map entries. For lists, use `at(sequence,index)`
with a zero-based index or `first(sequence,default)`. Guard `at` on an empty list
with `choose`; only the selected branch executes. Use `map_items` to construct a
map from another map, and `map_sequence` to construct a sequence.

For auctions, `reduce("sort_records",rows,fields=["bid","slot"],descending=[true,false])`
orders bids high-to-low, then breaks ties by ascending slot. `let` can name pending
bids or a ranked list within one expression, avoiding repeated serialized trees.
The catalog applies to native state expressions; workflow scoring uses a separate
expression vocabulary.

## Evaluate a calculation without running the mechanism

`ep state evaluate` parses the same native expression syntax used by fields and
effects. It executes no transition and writes no file. Use it to inspect constants,
probe a calculation, or obtain a keyed draw without constructing a disposable
machine or supplying Python code:

```sh
ep state evaluate --expression 'let("values",[12,8],maximum(local("values")))'
ep state evaluate --file contest.json \
  --expression 'seeded_integer(constant("seed"),0,arg("total"),scope=constant("draw_scope"),key="winner")' \
  --inputs '{"total":20}'
ep state evaluate --file ledger.json --expression 'field("stock")-arg("amount")' \
  --inputs '{"amount":3}' --state '{"stock":8,"claims":{}}'
```

Without `--file`, constants and state are empty. With it, the initialized state is
used unless `--state` supplies a complete JSON snapshot. Snapshot fields must
exactly match the machine and pass their declared types. `--inputs` and `--current`
are JSON maps for the native input and participant namespaces. Inputs do not pass
through a command contract: this probes an expression, not the validity or effect
of a transition. Use `state simulate` to check commands and guards.

The JSON receipt reports `value`, `read_only`, `machine` and `state_source`.
Evaluation uses the bounded native interpreter and its installed capabilities;
arbitrary Python, imports and attribute execution are unavailable. The command
also works inside `orchestration author batch`, with the normal numbered receipt.
A calculation can deliberately select private investigator data, so its receipt
is not a participant view. Only declared machine views belong in participant data.

## Limit a read to the current task

A machine view may use author-controlled read parameters to select the data a
particular step needs. For example, define its `problem` field with
`get(field("book"),current("view_parameters.block"),[])`, then bind the read:

```sh
ep orchestration author state-read draft.json --step block-1-task \
  --state task-bank --machine ledger --scope group-1 \
  --parameter 'block="1"'
```

Repeat `--parameter NAME=JSON` for multiple literal values. Parameters are saved in
the read declaration, included in the workflow fingerprint, and shown in the
walkthrough. They are available only under `current("view_parameters.NAME")`.
They do not replace participant identity, become command inputs, or mutate state.
Participant traits and run context cannot override this reserved read namespace;
a read without parameters supplies an empty map. JSON objects resembling answer
references remain literal data. In the Python API, use
`state.by(scope).ledger.read(view_parameters={"block": "1"})`.

A parameter does not filter a view automatically: the machine's declared view
must use it to omit unrelated data. Test the exact saved view, not just visible
question text. An unselected future problem should be absent before the view is
persisted or sent to an interview. The experimenter controls parameters; never
accept them from participant input as an authorization mechanism.

Type bounds and numeric choices accept negative literals, for example
`number(minimum=-1,maximum=495)` and `choice([-1,0,1])`. Nonfinite numbers and
runtime expressions remain invalid type bounds. `get(mapping,key)` is shorthand
for `get(mapping,key,null)`; both serialize to the same native three-argument
expression. Use an explicit default when a missing key should have another value.

### Positional expression arguments

`ep state syntax --name NAME` reports the installed signature. Direct positional
operators now reject missing or extra arguments while authoring, before changing
the saved machine. For example, `minimum([2,3])` fails with an argument error:
write `minimum(2,3)` (two or more scalars). `maximum([2,3])` accepts one sequence.
`get(mapping,key)` defaults to null; an explicit third argument supplies another
default. `concat(...)` concatenates the text representations of its arguments.
These checks validate call shape, not the type of every runtime value. Existing
serialized native expressions retain their original runtime interpretation.


## Compiling a machine

```bash
ep state compile --example survey_quota --target rust -o quota-src
ep state compile machine.json --target native -o quota
ep state compile survey.ep --target wasm -o mechanisms.wasm
```

Use a new output directory for Rust source or a new file for a binary.
The experimental compiler accepts local Machine, SharedState and SharedStateMap
JSON or a Survey or Jobs package. Cargo builds use a lockfile and can fetch
dependencies. WebAssembly builds require the `wasm32-unknown-unknown` target.
Native and WebAssembly builds reuse a private per-user artifact cache. Use
`--no-cache` to bypass it or set `EDSL_RUST_CACHE_DIR` to choose the directory.
The host handles scope, storage and concurrency. Native executables accept JSON
Lines requests such as `{"op":"initial_state"}`. For multiple machines, set
`machine` to a key from `data.machines`. For in-process Rust simulations, check
`data.native_modules` for generated modules with a typed `State` API. The JSON
interface automatically falls back to general Rust code for unsupported layouts.
For repeated commands, `machine.session()` runs locally in pure Python.
Choose `machine.session(backend="rust")` to keep state in a Rust worker.
Both accept `session.execute_many([(command, inputs), ...])`. Save
`session.snapshot()` before exit if the state should survive. Check the manual's
testing and serialization chapter for the protocol and limits, including signed 64-bit
integers and unsupported Python algorithms.
