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

## Validate and replay

```bash
ep state validate --file machine.json
ep state inspect --file machine.json
ep state simulate --file machine.json --transitions transitions.json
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
