# EDSL researcher vignettes in Harbor

Can Codex infer the right EDSL question types, build a usable survey, and revise it after a follow-up? The default batch has 12 authoring and editing cases. The adapter reads the full [harness-evaluation catalog](https://github.com/expectedparrot/harness-evaluation) from a sibling checkout. It keeps the researcher messages, public files, local graders and point rubrics together by case.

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

- The Codex developer instruction loads `ep skills show edsl-harness` before work. The user sees the original research request. The agent can use the CLI or Python. Neither the rubric nor the intended question type is added to the request.
- Each trial uses a separate container. Follow-ups resume the same session. Scheduled inputs arrive after a checkpoint. Archived job cases use the existing loopback fixture and record the requests. No real respondents are contacted.
- Harbor's `captured` reward only confirms file collection. **Read `report.md` and `scores.csv` in the output folder for performance.** The grade command rebuilds the original evidence format under `records/`. The original evaluator reopens artifacts, probes behavior, and gives the transcript, observations, and files to its independent Pi judge. The judge awards full or zero credit per criterion. The catalog defines no universal pass threshold.
- Some checks use Docker to replay submitted programs against controls. Keep the original image and checkout available for grading. Run only trusted catalog code. Keep `runs/` private because it contains prompts, model logs, submitted files, and private grading material.
