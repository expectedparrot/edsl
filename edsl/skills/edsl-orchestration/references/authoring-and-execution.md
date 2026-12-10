# Workflow authoring and execution

## Build the protocol

Use `Workflow(name)` as an authoring builder and compile it to a serializable
`HumanWorkflow`. Each step contains a Survey, an assignee selector, dependency
edges, completion policy, optional conditions, visibility, and optional shared
state reads/writes. `after=` means a predecessor must complete successfully;
`after_settled=` waits for a predecessor to settle while allowing optional work
to be skipped.

Use typed handles from prior steps for answer/output references. Avoid manually
constructing Jinja expressions when a typed reference expresses the dependency.
Use `role("name")` to select participants by a trait. Validate that every step
has eligible participants and that each participant resolves to exactly one
executor in the `ExecutionPlan`.

## Portable experiments

For indivisible allocation units, use `AllocationVector(..., whole_numbers=True)`
or set `whole_numbers: true` on the serialized allocation-vector response
contract. Fractional values fail before submission intent; exactly integral
budget floats normalize to integers for native state commands. The default
preserves divisible allocations. Generated surveys state the restriction, and
the local browser receives the declared constraint and uses integer input steps.

The local renderer also supports fixed-length `QuestionRank` forms with
`use_code=False`. Answers are ordered lists of literal options; duplicates,
unknown options and wrong lengths are rejected. Keep `permissive=False` for this
renderer. Rank serialization preserves the answer-code setting explicitly.

For hosted presentation, use step metadata `humanize_schema` with the existing
Humanize question hooks/CSS contract. Workflow validation checks it against the
survey; `HumanizeDeliveryAdapter` forwards it to the normal hosted API and its
access/review controls. The local live renderer does not apply these settings and
rejects them for human work. Template `$literal` preserves source text containing
JavaScript `${name}` syntax. Do not treat browser event logs as state commands or
assume API-only model interviews perform JavaScript-dependent tasks.

For a stable decision form with changing information, `metadata.live_observation`
accepts exactly `version: 1`, a nonempty `targets` list naming declared read
targets, literal `title`, Jinja `text`, and `submission_policy: "latest_state"`.
The text can reference only `shared_state` and `participant`; selected reads
still use machine views and trusted participant context. Keep changing state
references out of that step's frozen survey. The local browser updates only the
panel and preserves entered answers. Live model prompts include the same text.

Observation-enabled submissions require the displayed `observation_id`.
Acceptance journals its immutable link alongside the answer/effects intent.
Retries must retain the same answer and observation. Older observations are
allowed; commands execute against current state and must enforce feasibility.
Identical displayed text reuses its ID even if hidden state changes. Explicit
participant history recalls the accepted observation. `check-item` exposes it
and supports `--expect-observation-text` / `--forbid-observation-text`.
Use `LiveWorkflow`/`serve`; batch runs, the virtual-time simulator, and Humanize
delivery reject this capability before provider calls. coopr integration,
dynamic form contracts, and reject-if-stale observation policies remain work.

`HumanStep.participant_history` is a sequence of serializable `ParticipantHistory`
nodes with `source_step` and explicit `questions`. Sources must be ancestors of the
receiving step. Each node projects only that recipient's completed source item;
it cannot select peers, other groups, raw state, or unselected questions. Missing,
skipped, superseded, and unanswered source work is omitted. Own recall is separate
from visibility permissions for shared outputs.

The coordinator copies recorded stems/options/answers and prepends the recall to
each current question for browser and LLM delivery. It atomically freezes the
structured history, each question's own stem, and rendered questionnaire;
reopening does not refresh them. Recall does not recursively copy context already
attached to an earlier question. Select all intended source turns explicitly.
Legacy renders without separate stems preserve their recorded text.
`check-item` exposes the stored projection and source item IDs. History-bearing
workflows use serialization version 4, while history-free bundles retain their
existing fingerprints.

Workflow question templates expand once. Values substituted from participant
answers, messages, traits or state views are literal data, not additional Jinja
source. Put authored expressions in the question template itself. Default model
presentations preserve frozen stems verbatim, including steps without history.
Use the standard model presentation or preserve the stem with
`{{ question_text | verbatim }}` in custom templates.

`WorkflowExperiment` bundles:

- a compiled `HumanWorkflow`;
- serialized `SharedStateMap` objects referenced by the workflow;
- Agents with stable participant names and JSON-serializable traits;
- an `ExecutionPlan` routing participants to `human`, `llm`, or `scripted`;
- optional metadata, including a deterministic seed.

Portable experiments reject functional Python questions and dynamic Agent
callbacks. Algorithm implementations must be registered in the runtime that
loads the bundle. Save the JSON with `experiment.save(path)` and validate it
with the CLI before running.

## Durable run invariants

The run directory pins the experiment, stores workflow lifecycle events in
`workflow.sqlite`, and stores each shared-state map in a separate SQLite file.
The instance definition is fingerprinted. Resume with the exact same experiment
and instance ID; changing the pinned definition is an error. Keep the run
directory as a unit when backing it up or moving it.

`WorkflowExperiment.run` advances scripted work and LLM batches until completion
or a declared pause. LLM executors may call model providers. Supplying
`responses` replays answers for non-scripted work and prevents model calls;
scripted executors continue to use their configured literal answers.

Human delivery is separate from this automated run loop. Use `ep orchestration
serve` for local browser delivery with human, scripted, and LLM participants.
It uses a persistent run directory and preserves participant links on restart.
Use the CLI's Humanize lifecycle for email-based all-human plans. The Humanize
start path requires every participant to resolve to the `human` executor and
to have an email trait. Mixed Humanize/LLM routing and arbitrary delivery
adapters are not exposed through that path.

For first-affirmative completion, the native policy is
`{"type":"first_matching_answer","question_name":"decision","equals":"Buy"}`.
The authoring helper is `first_matching_answer("decision", "Buy")`. Nonmatching
responses leave peers active; one matching completed response supersedes
unaccepted work. If all assigned participants complete without a match, the step
also completes. Already accepted effects finish before successors become ready.
Exclusive allocation must still be enforced by an atomic shared-state command.


### Persisted deadlines

Live steps can declare `metadata.deadline` as JSON: `{"version":1,"seconds":60,"anchor_step":"ready","on_expiry":"skip"}`. The optional anchor must be an ancestor and starts the clock at its settlement. Without it, first readiness starts one shared clock for the step. `on_expiry:"answer"` requires complete literal `answers`; inspect their `response_source:"timeout"` separately from participant responses. Late new submissions are rejected transactionally; accepted intents recover after expiry. Refresh, retry, pause and restart never extend the deadline. `LiveWorkflow` drives expiry and countdowns; a custom host must call `coordinator.advance_time(instance_id)`. Batch execution, Humanize and the virtual simulator reject deadlines. A default on a live-observation step captures a fresh server observation and records timeout provenance; it does not claim the participant saw that new display. Failed sessions still require recovery.
## Shared definition format

Stateful workflows serialize as version 5, with a `state_definitions` table and
local `{"$state_definition":"state_0"}` references in reads, writes and conditions.
Each entry is native shared-state data, not executable code. Edit the table entry
when intentionally changing all of its references. Older inline workflows remain
readable; strict saved-content checks still apply when resuming. Standalone state
operations retain inline definitions. The Python construction API also supports
`workflow.to_dict(inline=True)` for an integration requiring the earlier format.
