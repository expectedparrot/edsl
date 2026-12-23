# Hosted experiments

Remote commands require Coopr's `feat/hosted-experiments` API; they are not a
claim that the feature is deployed. Experiments remain serializable data.
Authentication uses the configured owner API key. No command prompts for a key.

```sh
ep orchestration hosted validate --file experiment.json
ep orchestration hosted publish --file experiment.json --output deployment.json
ep orchestration hosted launch DEPLOYMENT_UUID --output run.json
ep orchestration hosted status RUN_UUID
ep orchestration hosted export RUN_UUID --output completed-run.json
ep orchestration hosted export RUN_UUID --output completed-run.ep
ep orchestration hosted jobs RUN_UUID --page 1 --page-size 25 --output jobs-page-1.json
```

Run `hosted validate` before publishing. Include `--presentation presentation.json`
when using a custom matrix or market presentation, and use the same `--url` as
publication. It sends the definition to the authenticated host for a read-only
compatibility check. It creates no deployment, run, participant links, or model
jobs. Success returns counts, limits, a definition hash, and the host's EDSL
revision. An incompatible definition exits with code 5 and returns the report in
`error.details[0]`, including the actual count that exceeds a limit.

`work_items_upper_bound` counts every assigned step, including branches that may
be skipped. It is not an estimate of model requests or cost. A successful report
checks admission to that host; rehearse the game separately to verify outcomes.
The host currently permits 32 participants, 200 steps, and 2,000 assigned work
items. The default `compensation-choice` and `continuous-asset-market` templates
have 247 and 246 steps respectively and exceed that limit. Validation reports
this without changing their parameters; choose any protocol revision explicitly.

Each command returns the normal JSON envelope. Check `status` and `warnings`.

An `.ep` export produces a private FileTree snapshot containing the full
`run.json`, separate `definition.json` and `presentation.json`, a `README.md`
index, an offline `protocol.html` flow diagram, and `run.html` for recorded
answers and execution evidence. The protocol diagram describes the saved design;
the run review shows the saved assignments and their outcomes. No model calls or publication occur. Use a
new `.ep` path for each snapshot; existing packages are not overwritten. Other
output suffixes retain the JSON export behavior. `--format json|filetree` can
make the choice explicit; FileTree requires `.ep`.

```sh
ep validate --file completed-run.ep
ep inspect completed-run.ep
ep file-trees materialize completed-run.ep --output completed-run
```

Analyze accepted `items[].answers` together with item status and timeout
attribution. Rejected execution replies, skipped tasks, and missing answers
remain in `run.json`; the package does not turn them into synthetic Results rows.

## Review a saved run

Open the materialized `run.html`, or generate a standalone review from an older
FileTree or JSON export:

```sh
ep orchestration hosted review --file completed-run.ep --output review.html
```

This command is local, requires a new `.html` output path, and makes no model
calls. The assignment matrix follows protocol order, shows prerequisite
connections, and labels human, LLM, timeout, and unanswered records. Scripted
test executions are marked. Select a cell to inspect accepted answers, frozen
forms, submission observations, deadline evidence, and accepted/rejected attempts.
Other views expose executions, run events, state journals, operator interventions,
and the remaining run metadata. Search filters the current view; journal versions
belong to their individual states, not a global event ordering.

The HTML retains the full exported evidence, including prompts and private state,
so share it with the same care as the source package. Saved forms, model text,
and custom presentation code are displayed as inert text. The review does not
execute experiment rules, replay the run, infer unrecorded attention, or establish
provider authorship. It checks the export format, definition fingerprint and
counts; it is an inspector, not a complete evidence audit. Use `hosted results`
for the additional selected-assignment and accepted-response checks described below.

## Analyze recorded work items

Project a saved JSON export or FileTree into Results locally, with no API key,
server access, or model calls:

```sh
ep orchestration hosted results --file completed-run.ep \
  --step 'g*-r*-choose' --output choices.ep
ep validate --file choices.ep
ep results sql choices.ep --query "SELECT [scenario.hosted_response_source] AS source, [answer.action] AS choice, COUNT(*) AS items FROM self WHERE [scenario.hosted_response_source] IN ('human', 'llm') GROUP BY 1, 2"
```

Use step names from the protocol diagram. Repeat `--step` or quote a glob to
combine rounds/groups. Every pattern must match. Selected steps must have the
same question names, order and types; use separate packages for different forms.
Output must be a new `.ep` path. The receipt lists selected steps, row count,
status counts and response sources without printing answers.

Each row is one assigned work item, not one participant. Skipped, failed and
unfinished items remain as rows with no answer. Timeout defaults remain as their
accepted answers. Filter explicitly to count participant or worker choices:

| Scenario column | Meaning |
| --- | --- |
| `hosted_run_id`, `hosted_work_item_id`, `hosted_step` | Stable identifiers for joining to the full export. |
| `hosted_status`, `hosted_run_status` | Item and run status at the saved snapshot. |
| `hosted_response_source` | `human`: accepted participant submission; `llm`: accepted worker submission; `scripted`: declared fixed answer; `timeout`: default; `unanswered`: no accepted answer. |
| `hosted_executor_kind` | The assigned human, LLM, or scripted executor. |
| `hosted_evidence_source` | Accepted worker evidence label, such as `scripted_test`, `owner_worker` or `coopr_worker`; null otherwise. |
| `hosted_model_placeholder` | True for human and scripted rows, which use a test-model placeholder in Results' required model slot. Their metadata distinguishes the two kinds; neither represents a provider call. |
| `hosted_form_frozen`, `hosted_execution_id` | Whether a frozen form is available, and the accepted worker execution, if any. |

Model fields for LLM seats describe the saved executor configuration, not a
provider-call count or a reconstruction of unrecorded generation defaults. Use
the source columns rather than the model name alone to identify who answered.
Iteration is zero; repeated rounds are distinct work items identified by step.

Scripted rows record zero provider calls and retain their literal executor
configuration. Projection checks accepted scripted answers against their frozen
form and declared answers, and rejects model executions attached to a scripted
seat. Timeout defaults for a scripted seat remain labeled `timeout`.

Accepted worker prompts come from the accepted execution; late or failed replies
never replace them. `metadata.hosted_experiment` preserves the original work item
and related executions, including rejected replies. The whole run's event/state
journals and interventions remain in the source FileTree/JSON.

The package's Survey is the first selected step's authored survey. Each row's
question attributes retain its frozen wording and menu, including claim-time
worker information. Without a frozen form, wording and options remain unknown.
Freezing or accepting an answer alone is not evidence that a human viewed the
form: exposure stays unknown instead of being inferred. Inspect the recorded
observations when exposure matters.

`hosted jobs` reads the owner's managed job ledger: participant/step, remote job
status, answer acceptance receipt, and recorded cost in Coopr credits. Without
`--output`, the selected page is returned in `data`; with it, the page is saved
privately and stdout contains its path, page number, total count and summary.
Repeat with successive `--page` values to collect more jobs (maximum page size
100). Summary totals cover the run, not only the page. Each response has its own
`snapshot_at`; pages read while execution continues may reflect different times.
Queued estimates are excluded from cost totals. Null means no recorded terminal
cost is available; zero means a zero amount was recorded. These are live job-log
amounts, not a final invoice. Remote completion and answer acceptance are separate:
a result arriving after a pause or deadline may be retained without accepting it.
Add `--url http://localhost:8000` to each remote command for a development host.
The local `results` projection does not accept or need a host URL.
Publication accepts an optional `--presentation presentation.json`.
For example, build an asset market and its browser desk entirely with CLI commands:

```sh
ep orchestration templates build continuous-asset-market \
  --set rounds=1 --set action_limit=3 --set period_seconds=120 --output market.json
ep orchestration market-presentation --file market.json --output presentation.json
ep orchestration hosted publish --file market.json --presentation presentation.json \
  --output deployment.json --url http://localhost:8000
ep orchestration hosted launch DEPLOYMENT_UUID --output run.json --url http://localhost:8000
```

Use the deployment ID in the publish receipt. This example creates four human
seats; the private links are in `run.json` under `run.participant_links`. The host
uses EDSL's order book, account and trade-confirmation renderer with the same
recorded workflow actions. Tutorial admission is not yet supported on the host.

The launch file retains private human links; stdout reports their count and the
file path. Retry launch using the same output file: the run UUID is saved before
the request. If the server created a run but its initial response was lost, its
tokens cannot be recovered; use `hosted replace-link` to replace them.

## Recover a human participant link

List human seats and their current link generations, then replace one explicitly:

```sh
ep orchestration hosted links RUN_UUID
ep orchestration hosted replace-link RUN_UUID --participant 'group-1-player-1' \
  --expect-generation 0 --reason "Participant lost their browser link" \
  --output replacement.json
```

Use the participant and generation returned by `links`. That command never
returns capabilities. `replace-link` invalidates the previous link while
preserving accepted answers and shared state. The new relative URL is saved in
`replacement.json` under `link.path`; combine it with the saved `server` origin.
The file is private (mode 0600), and stdout contains only its path and receipt
metadata. The owner audit records the reason and generation without the token.

The request is saved before HTTP. Repeat the same arguments and output path after
an interrupted response. A successfully saved receipt is reused without a new
request; it is a record of issuance, not confirmation that the link is still
current. If the response was lost after the server replaced the link, retrying
the pending request returns a stale-generation error and leaves the current
link intact. Run `links` again and explicitly use its current generation with
a **new output path** to issue another link. The CLI does not silently advance
the generation or retry writes. Keep the same `--url` on each command for a
development host. The browser owner monitor provides the same recovery operation.

## Coopr-managed LLM worker

On a host with the experiment Celery worker and sweep scheduler configured:

```sh
ep orchestration hosted automation RUN_UUID --enabled --max-jobs 20 \
  --reason "Start bounded pilot" --output enable-worker.json
ep orchestration hosted automation RUN_UUID --disabled --max-jobs 20 \
  --reason "Stop new jobs" --output disable-worker.json
```

Enabling permits the host to submit private fresh jobs using the run owner's
normal Coopr account and billing path. It can incur charges after the CLI exits.
Launch alone does not enable it. `--max-jobs` bounds cumulative reserved managed
jobs, including failed/cancelled reservations. It is not a currency limit or a
count of provider requests, and does not reset on restart or reconfiguration.
Increasing the cap requires a new explicit intervention. Owner-operated workers
are independent of this cap.

The output file saves the action ID before HTTP. Retry the same command/path
after an interrupted reply; use a new path to change configuration. These actions
appear in the owner audit history. Add the same `--url` to both commands when
using a development host.

Disabling prevents new dispatches while still collecting an in-flight job;
valid answers from it can still advance the run. Pause the run to invalidate
outstanding answers. Neither action cancels an already running provider job.
The host reserves one job at a time per run and resumes saved jobs after restart.
If dispatch acknowledgement is lost, it watches the same job rather than
automatically resending it. A permanently queued `dispatch_unknown` job needs
operator investigation. The owner monitor and export expose these states.

## CLI-operated LLM worker

```sh
ep orchestration hosted work RUN_UUID --output worker --execute
```

This drives ready LLM seats through ordinary remote EDSL Jobs, using the active
inference account and its normal billing path. It requests fresh inference,
saves private Jobs/Results packages and job receipts, renews leases, and submits
results. It waits when humans or other workers must act. `--max-items` defaults
to 2000 and `--timeout` to 3600 seconds. Check `data.state`: a timeout can leave
it `running` with a pending claim.

Resume with the same command and directory. A saved remote job is polled, not
submitted again. A saved settlement is retried without inference. The manifest
pins the experiment host and inference environment; switching either requires
a different directory.

If job creation was not acknowledged, the worker stops rather than automatically
launching another potentially billable job. Use `ep jobs list --page 1 --page_size
50` to find the job whose description names the claim, then reconcile it:

```sh
ep orchestration hosted attach-job --claim worker/CLAIM_UUID/claim.json --job JOB_UUID
```

This verifies the remote job's claim description and full definition before
attaching its receipt. Then resume `work`. Do not delete a submission marker to
force a repeat. These steps prevent blind retries; they do not guarantee exactly
one provider call across independent workers/crashes. Server exports retain
job/Results UUIDs as owner-submitted provenance.

## Individual LLM interviews

Human seats use browser links. For a configured LLM seat:

```sh
ep orchestration hosted claim RUN_UUID --output turn-001
ep run turn-001/job.ep --fresh --output turn-001/results.ep
ep orchestration hosted submit --claim turn-001/claim.json --results turn-001/results.ep
```

After `claim`, inspect `data.state`. Only `claimed` means there is work to run.
`idle` means another participant/worker must act; `stopped` means the run is no
longer running. A retried claim may be `settled` or `expired`. Do not execute those.
Claiming makes no model calls. `ep run` may incur charges in the active EDSL
inference environment; the hosted `--url` does not change that environment.

The claim directory stores its request ID before contacting the server. Reuse it
after a network error to recover the same claim, and choose a **new directory**
for each next turn. A directory lock prevents concurrent CLI mutations. The saved
Jobs contains the exact frozen survey, participant and configured model. Do not
change those components. `submit` checks the Results against them, requires one
complete interview with prompt/response evidence, and saves its submission before
sending it. Resubmitting the same Results is safe; conflicting replies are rejected.

Leases expire after five minutes. While a job is running, renew with:

```sh
ep orchestration hosted heartbeat --claim turn-001/claim.json
```

Renewal is limited to one hour from the attempt's start. Long remote jobs require
background execution/status polling and heartbeats; `hosted work` automates that
loop. A late submission is saved but returns `accepted: false`.
Do not interpret a successful HTTP response alone as an accepted game move.

Record a known execution failure with `ep orchestration hosted fail --claim
turn-001/claim.json --kind provider_timeout`. The host enforces bounded retries
and distinguishes retryable errors from authentication/balance/model failures.
Avoid re-running a paid job merely because a submission acknowledgement was lost;
retry `submit` using the saved Results instead.

Exports distinguish owner-submitted evidence from server-collected
`coopr_worker` evidence; neither is independent proof of provider authorship.
Test-service results are explicitly labelled `scripted_test`.
The JSON export is not a Results object. Use `.ep` output to retain it in a
FileTree with the protocol walkthrough and index.

## Standalone guided practice

The compatible Coopr host can run the existing tutorial definition directly:

```sh
ep orchestration tutorial asset-market --output practice.json
ep orchestration hosted validate --file practice.json
ep orchestration hosted publish --file practice.json --output practice-deployment.json
ep orchestration hosted launch PRACTICE_DEPLOYMENT_UUID --output learner-01.json
```

Launch a separate run for each learner. Each gets a private guided-practice link,
isolated balances and state, checked answers, and durable progress. The example's
partners use declared literal answers, so it creates no model jobs. The normal
export/review commands preserve practice evidence and label scripted actions.
Do not attach a separate market/matrix presentation: the definition already
declares the practice renderer. A replacement participant link preserves it.

To make completion a prerequisite for a main run:

```sh
ep orchestration hosted validate --file experiment.json \
  --practice-deployment PRACTICE_DEPLOYMENT_UUID
ep orchestration hosted launch MAIN_DEPLOYMENT_UUID \
  --practice-deployment PRACTICE_DEPLOYMENT_UUID --output session.json
```

Preflight checks the owned tutorial and reports private-run count, assignments
per practice run, their combined total and the 2,000-item limit. It creates no
runs or participant links. Invalid tutorial types or excess assignments return
validation errors; a missing or inaccessible tutorial returns not found.

Both published definitions must belong to the same owner. Coopr creates a private
practice run for each human, reached through their main-game link. The main game
starts only after every learner completes all declared tutorial assignments;
its clocks and automatic turns do not begin during practice. Practice requires
literal partners and untimed steps, with at most 2,000 combined child assignments.
There is no dropout timeout or completion waiver. The launch receipt preserves
this policy across retries and rejects changes to it.
Tutorial-backed launches allow 120 seconds for the response because all child
runs are created in the same transaction; connection establishment and ordinary
requests retain their 30-second timeouts. After a lost response, retry using the
same saved session receipt, not a new run ID.

Refresh and replacement of a main-game participant link retain practice progress.
The main run's monitor shows completion per seat. Full exports include every
practice transcript; FileTree packages provide separate JSON and offline HTML
reviews under `practice/RUN_UUID/`. These are separate runs, not main-game outcome
rows. Use the saved practice JSON with `hosted results` to analyze compatible
practice steps explicitly.

A standalone `--return-url` is only a link. In linked admission the host uses its
own return path, and entering that path early cannot bypass the completion check.

## Audited operator recovery

Use `status` or the owner monitor before intervening. Every intervention requires
an expected run status, a reason, and a new durable receipt path:

```sh
ep orchestration hosted intervene RUN_UUID pause --expect-status running \
  --reason "Inspect unexpected output" --output pause.json
ep orchestration hosted intervene RUN_UUID resume --expect-status paused \
  --reason "Inspection complete" --output resume.json
ep orchestration hosted intervene RUN_UUID retry --expect-status failed \
  --item FAILED_ITEM_UUID --reason "Provider access repaired" --output retry.json
```

After an interrupted request, repeat the identical command/output path. The
saved ID is reused, and the host returns its original receipt without applying
another intervention. A path cannot be reused for a different reason, run,
server or action. The request and receipt are private files.

Pause and retry invalidate outstanding worker leases. Responses from those
leases remain recordable as rejected evidence, including after resumption.
Running provider jobs are not cancelled and may still incur charges. Resume
permits new claims; run `hosted work` again with its existing directory if it
stopped. Accepted answers, effects and frozen interviews are preserved.

Only failed LLM items can be retried. Repeat `--item` for multiple items.
After the initial three attempts are exhausted, each explicit retry can grant
one additional attempt, up to ten total for that item. Retrying only some failed
items leaves the run failed until all are recovered. The export includes every
operator intervention and its reason; these are protocol deviations researchers
can inspect and report.
