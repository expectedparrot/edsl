# Hosted experiments

These commands require Coopr's `feat/hosted-experiments` API; they are not a
claim that the feature is deployed. Experiments remain serializable data.
Authentication uses the configured owner API key. No command prompts for a key.

```sh
ep orchestration hosted publish --file experiment.json --output deployment.json
ep orchestration hosted launch DEPLOYMENT_UUID --output run.json
ep orchestration hosted status RUN_UUID
ep orchestration hosted export RUN_UUID --output completed-run.json
```

Each command returns the normal JSON envelope. Check `status` and `warnings`.
Add `--url http://localhost:8000` to **each** command for a development host.
Publication accepts an optional `--presentation presentation.json`.
The launch file retains private human links; stdout reports their count and the
file path. Retry launch using the same output file: the run UUID is saved before
the request. If the server created a run but its initial response was lost, its
tokens cannot be recovered; use the owner's seat-link API to rotate them.

## LLM interviews

Human seats use browser links. For a configured LLM seat:

```sh
ep orchestration hosted claim RUN_UUID --output turn-001
ep run turn-001/job.ep --output turn-001/results.ep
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
background execution/status polling and heartbeats; this command group does not
yet automate that loop. A late submission is saved but returns `accepted: false`.
Do not interpret a successful HTTP response alone as an accepted game move.

Record a known execution failure with `ep orchestration hosted fail --claim
turn-001/claim.json --kind provider_timeout`. The host enforces bounded retries
and distinguishes retryable errors from authentication/balance/model failures.
Avoid re-running a paid job merely because a submission acknowledgement was lost;
retry `submit` using the saved Results instead.

Exports contain owner-submitted evidence, not independent proof of provider
authorship. Test-service results are explicitly labelled `scripted_test`.
The JSON run export is not yet a Results or FileTree package.
