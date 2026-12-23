# Shared-state CLI commands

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
