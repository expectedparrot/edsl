# EP fieldwork pilot

Can an agent collect exactly the requested data, respect consent and recover cleanly from interruptions? Each [Harbor](https://github.com/harbor-framework/harbor) trial gets a fresh container, a synthetic transit panel, and a local HTTP service. The agent must make requests and return a CSV. The respondents and both model backends are simulated. Codex itself uses its normal account and consumes usage.

The main comparison varies tool access. Bare Codex can write any client using the supplied HTTP interface. The second condition adds the EDSL library and CLI, with the bundled skill directories removed. The third also installs the bundled skills for Codex. Both EDSL conditions get the same short note about the local provider. Tool choice is optional. A separate diagnostic explicitly requires the CLI, plus matching saved Results.

| Task | Required execution | Successful responses | Final rows |
| --- | --- | ---: | ---: |
| branch | Screen 21 consenting people, follow up with the eight riders | 29 | 29 |
| rotation | First two offers per person, in their assigned order | 42 | 42 |
| compare | Same offer and people for both simulated models | 42 | 42 |
| resume | Keep 14 prior responses and complete the missing pairs | 28 | 42 |
| retry | Handle four injected HTTP 429s, 25 attempts total | 21 | 21 |

The panel records requests in a root-only ledger. The verifier checks exact respondent, model and item combinations, order where required, the attempt budget and every answer. Count a pass only when `success=1`. The other rewards help diagnose failures. A perfect CSV without matching contacts fails. A QSF alone is useful for a survey-authoring benchmark but cannot demonstrate fieldwork. The pilot does not measure actual participation, live platform integration or model quality. Script retention and honoring the precise retry delay are requested but not scored.

## Reproduce

Use Docker Desktop or Docker Engine with Compose, Python 3.12, and a Codex login supported by Harbor. Run from this checkout. Keep Harbor logs outside the repository. Agent logs can include sensitive information. Use trusted images and disposable test credentials where possible. The agent needs network access for Codex. The simulated provider runs inside the container on loopback.

```bash
work=$(mktemp -d)
uv venv --python 3.12 "$work/runner"
uv pip install --python "$work/runner/bin/python" harbor==0.28.0
harbor="$work/runner/bin/harbor"
python3 harnesses/harbor/build.py "$work/tasks" --build
"$harbor" run -p "$work/tasks" -a oracle -n 4 -r 0 --no-force-build -o "$work/jobs" --job-name oracle
"$harbor" run -p "$work/tasks" -a codex -m openai/gpt-6-luna --ak skip_install=true -n 9 -k 3 -r 0 --no-force-build -o "$work/jobs" --job-name optional
python3 harnesses/harbor/report.py "$work/jobs/optional" > "$work/optional.csv"
```

The image build pins Codex CLI 0.175.0 and the OpenAI client at 2.44.0 in every condition. It checks each image in the agent’s actual login shell. For both EDSL images it runs a local interview, checks the ledger, and reopens the answer. To repeat those checks on existing images use `python3 harnesses/harbor/preflight.py`. To reuse a local Node base with Python dependencies already installed in /opt/venv, pass `--base IMAGE` with `--build`. The builder removes the prior editable EDSL install. Use the same three local image tags throughout a comparison and separate output directories for each suite. Use `--original` when generating the original routing brief. The default clarifies when to stop. To retest just the routing task, pass `-i 'branch-*'` to Harbor.

For the separate CLI diagnostic, generate five tasks against the existing skills image. Each trial must leave original `*.results.json` files. The extra verifier matches their rendered prompts, models and answers to the successful contacts. Review the trajectory to confirm CLI invocation. Files alone cannot prove which executable created them.

```bash
python3 harnesses/harbor/build.py "$work/required" --require-ep
"$harbor" run -p "$work/required" -a codex -m openai/gpt-6-luna --ak skip_install=true -n 3 -r 0 --no-force-build -o "$work/jobs" --job-name required
python3 harnesses/harbor/report.py "$work/jobs/required" > "$work/required.csv"
```

For inexpensive local controls, run these from a Python environment with this checkout's `ep` on PATH. The first runs a standard-library client and negative checks. The second runs the actual CLI, using fresh local jobs, and reopens saved Results. Neither needs Codex or a paid provider.

```bash
python -m pytest -q harnesses/harbor/test_pilot.py
python harnesses/harbor/check_ep.py
```

## Interpretation

Read the per-trial CSV alongside the headline pass counts. `seconds` measures Harbor agent execution time. Input tokens include cached tokens. `requests` and `retry_429` count local panel calls and rate-limit responses. They do not measure Codex API retries. The trajectory flags search tool inputs for EDSL references and common HTTP clients. These are review aids. Mentions include help lookups and generated code. A missing trajectory leaves both flags blank. Report infrastructure errors separately and never compare partial jobs as complete results.

[December 12 pilot results and failure analysis](history/2026-12-12.md)
