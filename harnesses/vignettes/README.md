# EDSL researcher vignettes in Harbor

Can an agent infer the right EDSL question types, build a usable survey, and revise it after a follow-up? The default batch has 12 authoring and editing cases. The adapter reads the full [harness-evaluation catalog](https://github.com/expectedparrot/harness-evaluation) from a sibling checkout. It keeps the researcher messages, public files, local graders and point rubrics together by case.

## Full four-harness comparison

[Results for 198 tasks per harness](history/2026-12-12-full-harnesses.md) cover Codex, Pi, OpenCode and Claude Code. The [case-level CSV](history/2026-12-12-full-harnesses.csv) includes scores, missed criteria, routing, timing and tool usage.

[Follow-up on rejected proofs and incomplete imports](history/2026-12-12-source-checks.md) compares the original and revised routing skill on two tasks.

[Dynamic option sampling](history/2026-12-12-option-sampling.md) tests per-interview draws, saved display evidence and reuse with new scenarios.

## First authoring baseline

On December 12, 2026, Codex `gpt-6-luna` earned **111/120 points**. Nine of 12 cases received full credit. All 12 loaded the router in their first shell command. Each ran once with the local EDSL checkout at `a133a238d` including working changes and catalog `c8fae35f`. See [case scores](history/2026-12-12-authoring.csv).

| Case | Points | Miss |
|---|---:|---|
| transit-reliability | 7/10 | Riders saw follow-ups for services they had not used. |
| delivery-auditor | 7/10 | The deadline classifier used examples instead of the respondent’s answer. |
| bakery-exit | 7/10 | The survey worked. The final reply omitted the choice between simulated and human respondents. |

Separate integration runs exercised delayed file delivery and a simulated job archive. The workshop check scored 9/10 because it accepted a fixed question order. The receipt investigation scored 10/10. These two scores are excluded from the authoring baseline. All 198 catalog entries generated successfully. The other 184 have not been run in this baseline.

## Run from the EDSL repository root

Use Python 3.12, Docker with Compose, Codex credentials and Pi configured for the catalog judge. The shared image comes from the sibling survey benchmark. Build that base once if `ep-survey-evals:local` is missing. Use a local Docker daemon with access to the output path.

```sh
../evals/.venv/bin/python ../evals/harbor_eval.py build --edsl "$PWD"
python3 harnesses/vignettes/build.py
```

Rebuild the vignette image after EDSL source changes. Rebuild the base too after dependency changes. The Harbor environment in `../evals/.venv` already has the version in [requirements.txt](requirements.txt). Grade in the Python environment with this checkout of EDSL installed. Both the candidate and independent judge use model accounts.

```sh
OUT=harnesses/vignettes/runs/authoring-next
../evals/.venv/bin/python harnesses/vignettes/run.py run "$OUT" --parallel 4
.venv/bin/python harnesses/vignettes/run.py grade "$OUT" --parallel 3
```

Use a fresh output path per batch. Repeat `--case NAME` on the run command for a subset, or use `--all` for the full catalog. Change the default sibling location with `--catalog PATH` on both commands. To generate and inspect tasks without model calls, use a separate directory.

```sh
python3 harnesses/vignettes/run.py prepare harnesses/vignettes/runs/catalog-preview --all
.venv/bin/python -m unittest discover -s harnesses/vignettes
```

## What is measured

- The Codex developer instruction loads `ep skills show expectedparrot` before work. The user sees the original research request. The agent can use the CLI or Python. Neither the rubric nor the intended question type is added to the request.
- Each trial uses a separate container. Follow-ups resume the same session. Scheduled inputs arrive after a checkpoint. Archived job cases use the existing loopback fixture and record the requests. No real respondents are contacted.
- Harbor's `captured` reward only confirms file collection. **Read `report.md` and `scores.csv` in the output folder for performance.** The grade command rebuilds the original evidence format under `records/`. The original evaluator reopens artifacts, probes behavior, and gives the transcript, observations, and files to its independent Pi judge. The judge awards full or zero credit per criterion. The catalog defines no universal pass threshold.
- Some checks use Docker to replay submitted programs against controls. Keep the original image and checkout available for grading. Run only trusted catalog code. Keep `runs/` private because it contains prompts, model logs, submitted files, and private grading material.

## Private Harbor Hub uploads

Automatic uploads are local to an opted-in checkout. Put the destination organization name on one line in `harnesses/vignettes/runs/.private-hub`. Keep `HARBOR_API_KEY` in the environment or the checkout's ignored `.env`. After a successful `run.py grade` under that runs directory, the runner publishes the graded job privately and checks ownership, access lists, trial count and mean rubric reward. Use `grade --no-upload` to keep a batch local. Preparing or capturing trials alone never publishes them.

The upload contains visible conversation and tool events, submitted workspace files, grade evidence and Harbor metadata. It excludes native provider sessions, hidden reasoning, setup logs and private catalog files. A credential scan includes nested ZIP packages. Only publish benchmark inputs and submissions suitable for that organization. Keep the per-batch `private-hub.json` receipt private. Changed grades need a fresh batch because Hub archives can be immutable.

Run these commands from `harnesses/vignettes` with the Harbor environment. The first checks the staged files offline. The second publishes or verifies an existing upload. The third downloads and checks every file against the receipt, including older archives where the stored directory differs from the Hub job name.

```sh
../../../evals/.venv/bin/python private_hub.py --org "$ORG" --dry-run runs/example
../../../evals/.venv/bin/python private_hub.py --org "$ORG" runs/example
../../../evals/.venv/bin/python private_hub.py --download runs/restored runs/example
```

Use `--verify-download` in place of `--download runs/restored` to check the archive in temporary storage.

## Inspect scores and trajectories

After grading, build the scorecard from one or more non-overlapping batches. Run from the EDSL root. The example combines the 12 authoring cases, two integration cases and remaining 184 cases.

```sh
cd harnesses/vignettes
python3 dashboard.py runs/authoring-20261212 runs/adapter-checks-20261212 runs/remaining-20261212 --out runs/baseline-20261212
../../../evals/.venv/bin/harbor view runs/baseline-20261212/viewer --jobs --host 127.0.0.1 --port 8342
```

Open the generated `index.html` in a browser. To serve it locally, run `python3 -m http.server 8340 --bind 127.0.0.1 --directory runs/baseline-20261212` in a second terminal from this same directory. Add `--watch` to the dashboard command to update files every 20 seconds while grades arrive. Refresh the page to see updates.

The scorecard sorts cases by lost points, elapsed time, tool errors or call count. Click a row for the original request, rubric decisions, judge evidence and final reply. An area includes every case with a matching capability, so a case can appear in multiple areas. The overall score counts each case once. The separate offline subtotal omits `fintech-instruments` and `fintech-reuse`, which need access to the public object library.

**Inspect in Harbor** opens the relevant trajectory in [Harbor Viewer](https://docs.harborframework.com/results/view-job-results). The dashboard builds derived jobs under `viewer/` containing the graded trials, evidence, and a normalized reward of earned points divided by possible points. The original capture rewards remain unchanged. Keep these local views private. The derived jobs are for viewing, not resuming.

Harbor 0.28 also has `harbor analyze`. It launches an additional evaluator agent, so it can incur separate model charges. To investigate a specific hypothesis, use a custom rubric, a small trial limit and `--failing` on a graded job. Run `harbor analyze --help` for the available options. The default analysis focuses on task specification and reward hacking.

## Full baseline, December 12, 2026

[All 198 case scores](history/2026-12-12-full.csv) total **1,850/1,980 points (93.4%)**. 165 cases received full credit. The 196 cases with available inputs earned 1,848/1,960 (94.3%). The offline restriction prevented two public library lookups. Both scores remain in the overall total.

The 12 authoring cases and two integration cases above were reused. The other 184 ran at `7a27183eb` with the same EDSL package source and original catalog. Codex loaded the routing skill on its first shell command in 197 cases. The remaining request explicitly asked for `ep unpack` first and the agent loaded the skill second. One run per case and one model judge limit how precisely we can estimate repeatability.

| Overlapping area | Cases | Full credit | Points lost |
|---|---:|---:|---:|
| Results analysis and reporting | 75 | 62 | 60 |
| Survey flow and dependencies | 48 | 39 | 33 |
| Survey design | 26 | 20 | 15 |
| Human survey configuration and interaction | 20 | 18 | 4 |
| AI interviewing | 4 | 4 | 0 |

Start improvements with `clinic-household-flow` and `library-priorities`. Check who answered before counting households or applying survey weights. In `pickup-unpack-first` and `weekend-pickup-calibration`, the same failure recurred on replacement data. Preserve raw interview counts separately from rates that give every simulated shopper equal weight.

Choose **Check and judge disagree** to audit 17 criterion decisions across 10 cases. A disagreement is a review signal. Of the 70 cases with at least one tool error, 59 earned full credit.

Two valid logs needed Unicode-safe parsing. For `repair-coding-queue`, artifact capture dropped the execute bit. The recorded successful direct invocation established the intended permission. The grading copy was repaired and regraded from 7 to 10, with original evidence retained in the private run directory. Subsequent captures preserve execute bits.

## Diagnose and compare runs

See the [ranked backlog and error taxonomy](history/2026-12-12-analysis.md) and [case review](history/2026-12-12-review.csv). The [Harbor analysis rubric](failure-analysis.toml) is for diagnosis after grading. Supply it with `--rubric` to `harbor analyze` on a scored viewer job. Include successful trials when investigating retries.

Compare two complete sets of graded batches from this directory. The comparison checks case digests, candidate and judge settings, criterion IDs and point values. It reads the original scores and excludes transcript text from the CSV.

```bash
python3 compare.py --before runs/{authoring,adapter-checks,remaining}-20261212 \
  --after runs/results-reviewed > runs/comparison.csv
```

Check improvements and regressions together. Keep the model, catalog, evaluation protocol and inputs fixed across repeat runs. Record source changes and fixture instructions separately. Keep private Hub links, session logs and raw jobs out of Git.

The [first rerun](history/2026-12-12-comparison.csv) earned 1,841/1,980, down nine points. A subsequent [12-case follow-up](history/2026-12-12-panel.csv) earned 113/120 with the revised display guidance. See the [analysis](history/2026-12-12-analysis.md) for the trial replacement, scoring issues and tool costs.

## Repeat the 75 Results tasks

The [paired Results report](history/2026-12-12-results.md) covers two rounds of the same 75 requests. Each batch has a fresh output directory. The commands below use Bash from this directory, with the built image, original catalog and judge setup above. Set `OUT` to an unused directory under `runs/`.

```bash
set -e
OUT=runs/new-comparison
mkdir "$OUT"
args=()
while IFS=, read -r round name rest; do
  if [[ $round == 1 ]]; then args+=(--case "$name"); fi
done < history/2026-12-12-results-pairs.csv
for batch in base1 revised1 revised2 base2; do
  guidance=working
  if [[ $batch == base* ]]; then guidance=5c428eba7; fi
  ../../../evals/.venv/bin/python run.py run "$OUT/$batch" --parallel 10 \
    --guidance "$guidance" "${args[@]}"
  ../../.venv/bin/python run.py grade "$OUT/$batch" --parallel 4
done
python3 paired.py --before "$OUT"/base{1,2} --after "$OUT"/revised{1,2} > "$OUT/pairs.csv"
```

`--guidance` mounts read-only copies of the router and Results skill files from the selected Git revision or the current working tree. Other skills and the CLI come from the same image in both arms. Each plan records the image ID and file hashes. Omitting the option uses the unmodified image. The comparison rejects different images, changed guidance within an arm, altered task snapshots in the plans, and incompatible grading protocols. Each bootstrap draw resamples whole cases with their paired repeats.

See the [source-based reporting experiment](history/2026-12-12-computation.md) for the 12-task follow-up and its manual CSV checks.

## Compare Codex, Pi, OpenCode and Claude Code

The [four-harness report](history/2026-12-12-harnesses.md) covers two fresh rounds of 12 Results requests. Run from this directory with the same catalog, Docker and judge setup as above. The base evaluation image must provide Pi and OpenCode v2 alongside Codex. The panel image installs Claude Code and permits Anthropic API traffic through the model proxy. Codex uses its usual auth file. Pi and OpenCode use `OPENAI_API_KEY` and Claude Code uses `ANTHROPIC_API_KEY`. The runner reads the relevant variable from the environment or the EDSL checkout's private `.env`.

```bash
set -e
python3 build.py
docker build -t ep-vignettes:panel - < Dockerfile.panel
for round in 1 2; do
  for agent in codex pi opencode claude; do
    batch="runs/four${round}-$agent"
    ../../../evals/.venv/bin/python run.py run "$batch" --results-panel --harness "$agent" --parallel 3
    ../../.venv/bin/python run.py grade "$batch" --parallel 4
  done
done
python3 panel.py runs/four{1,2}-{codex,pi,opencode,claude} > runs/harnesses.csv
```

Use fresh directories for each run. `panel.py` assigns rounds in argument order for each harness and checks input digests, grading protocol, models, trial uniqueness and image identity. For a full comparison, replace `--results-panel` with `--all --panel-image` on every run, including Codex. Use `--case` with `--panel-image` for subsets. All four adapters resume the same conversation for follow-ups, deliver late fixtures after saving the previous workspace, and point archive tasks at the same local job service. OpenCode emits one event stream per turn, so retain the numbered logs alongside the last trajectory. Granting all four jobs high concurrency simultaneously can exhaust Docker network slots.

Each agent gets the same EDSL routing text through its own instruction mechanism. The grader uses the original catalog's checks and independent judge. The report counts successful router loads in the first shell invocation. Agents can group multiple shell commands in a single call. Native tool errors and token accounting differ across harnesses. Keep all provider logs and generated jobs private.
