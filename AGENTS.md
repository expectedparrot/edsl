# Agent Guide: EDSL CLI

This guide is for coding agents and automation using the EDSL command line. Use `ep` in examples. `edsl` and `python -m edsl` are equivalent entry points when `ep` is not installed.

## Operating Model

The CLI is designed for programmatic use.

- By default, stdout is a single JSON document.
- Stderr is for diagnostics and logs.
- Commands should not prompt interactively.
- Parse JSON responses and inspect `status`. For an explicit raw-output option, check the exit code before consuming stdout.
- Read `warnings`; lower-level output may be captured there to preserve the JSON envelope.
- Do not scrape prose, progress lines, URLs, or table output from stdout.
- Prefer `.ep` packages for durable EDSL objects.

Success envelope:

```json
{
  "status": "ok",
  "data": {},
  "warnings": []
}
```

Error envelope:

```json
{
  "status": "error",
  "error": {
    "code": "USAGE_ERROR",
    "message": "What failed",
    "suggestion": "What to try next"
  }
}
```

Exit codes:

| Code | Meaning |
| --- | --- |
| `0` | Success |
| `1` | General error |
| `2` | Usage error |
| `3` | Resource not found |
| `4` | Authentication error |
| `5` | Validation error |
| `6` | Remote service error |

## Discover Commands For The Task

Go directly to a known operation. Check its `--help` for syntax. For an
unfamiliar task or method, run `ep search "<short task description>"` and
follow a relevant `data.results[].next_command`. For local guidance only,
add `--kind skill --kind package`. Use general terms since an authenticated
search can also query hosted objects.

For common tasks, these shortcuts skip search. To read a skill overview,
run `ep skills show NAME --reference SKILL.md`.

| Task | Skill | Targeted help when needed |
| --- | --- | --- |
| Create or edit a survey | `edsl-surveys` | `ep surveys create --help` |
| Answer a local survey or resume assigned interviews | `edsl-surveys` | `ep surveys take --help`, `ep jobs take --help` |
| Pretest a questionnaire or assess reliability | `edsl-survey-pretesting` | `ep surveys pretest --help`, `ep results scale --help` |
| Ask a model or run a saved job | `edsl-run` | `ep run --help` |
| Import a respondent CSV | `edsl-agent-lists` | `ep agents create --help` |
| Create a human survey link | `edsl-human-survey` | `ep humanize create --help` |
| Grade responses with an answer key | `edsl-results-scoring` | `ep results score --help` |
| Compare categorical predictions or raters | `edsl-results-classification` | `ep results classification --help`, `ep results agreement --help` |
| Calibrate or diagnose survey weights | `edsl-results-weighting` | `ep results rake --help`, `ep results weights --help` |
| Summarize or export saved answers | `edsl-results` | `ep results select --help` |
| Query nested answers or combine surveys in SQLite or DuckDB | `edsl-results-database` | `ep results sql --help`, `ep results export --help` |
| Analyze recorded inference costs and failures by model | `edsl-results-inference` | `ep results cost --help`, `ep results sql --help` |

Use help to resolve missing flags, schemas before constructing serialized JSON,
and `ep schema list` when choosing an unfamiliar question type. Once the needed
syntax is known from installed guidance, proceed to the task and verify its
saved output. `ep --help` is the command inventory; `ep info` is for version and
configuration diagnostics and redacts credentials.

`ep info` reports version, configuration, and the active CLI entry point, Python interpreter, package directory, and source commit when available. Compare these paths when a documented command is missing.

For harness setup and the `expectedparrot` routing skill, see
[`harnesses/README.md`](harnesses/README.md). For a multi-file study, see
[`edsl-study-files`](edsl/skills/edsl-study-files/SKILL.md) for layout and
handoff examples. Follow the existing project or package conventions.

## Command Inventory

Top-level commands available in the CLI:

| Command | Purpose |
| --- | --- |
| `agents` | Create or transform `AgentList` objects. |
| `auth` | Manage authentication. |
| `balance` | Show Expected Parrot credit balance. |
| `check` | Check Expected Parrot URL and API key connectivity. |
| `clone` | Clone a shared object into a local `.ep` package. |
| `costs` | Track estimated and actual job costs in a ledger. |
| `credits` | Open or return the Expected Parrot credits page. |
| `delete` | Delete a remote object. |
| `edit` | Push a Survey package to Coopr and open its collaborative editor. |
| `humanize` | Create and manage human surveys. |
| `info` | Show version, config, and diagnostics. |
| `inspect` | Inspect local packages/files or remote objects. |
| `jobs` | Build, inspect or take local jobs and manage remote jobs. |
| `metadata` | Read object metadata. |
| `models` | List models or create `ModelList` files. |
| `objects` | Namespace for remote object commands. |
| `open` | Render/open an object as HTML. |
| `profile` | Show authenticated profile. |
| `profiles` | Manage local environment profiles. |
| `pull` | Pull latest remote object data into a package. |
| `push` | Push or patch an object on Expected Parrot. |
| `results` | Query and export `Results`. |
| `run` | Run jobs/questions. |
| `scenarios` | Create or transform `ScenarioList` objects. |
| `schema` | Introspect object and question schemas. |
| `search` | Discover skills, packages, playbooks and objects with positional search terms. Use `--query` for object-only search. |
| `search-sources` | Inspect or replace the collections and playbooks used for discovery. |
| `settings` | Show remote EDSL settings and rate-limit diagnostics. |
| `share` | Share an object with a user. |
| `shared` | List users an object is shared with. |
| `surveys` | Create, edit and take `Survey` objects. |
| `unpack` | Unpack a `.ep` package for inspection. |
| `unshare` | Remove user access to an object. |
| `unzip` | Alias for `ep unpack`. |
| `update-metadata` | Update remote metadata without object changes. |
| `user-input` | Read pending user surveys and submit host-collected responses. |
| `validate` | Validate questions, surveys, jobs, and saved Results. |
| `workflow` | Define and verify evidence-backed task workflow gates. |

## Workflow Gates

Use workflows when an agent-managed task needs a durable definition of done.
The agent or its loaded skills decide which gates apply; EDSL does not impose a
universal study workflow.

```bash
ep workflow init --name color-survey --root .
ep workflow gate set --json '{"gates":[{"name":"plan-approved","description":"User approved the plan","verification":{"type":"user-approval"}},{"name":"report-rendered","description":"Promised HTML exists","verification":{"type":"file-exists","path":"writeup/report.html"}}]}'
ep workflow freeze --evidence "User approved the plan and gate set"
ep workflow gate attest plan-approved --by user --evidence "Approved in conversation turn 8"
ep workflow gate verify report-rendered
ep workflow status
ep workflow audit-files
```

Gate setup is atomic. Gates pass in order, automatic gates cannot be attested,
and clearing an earlier gate invalidates passed downstream gates.

For research discovery, run `ep search "<research decision>"` and follow the relevant `data.results[].next_command`. Use `ep search-sources` to inspect the default sources and `ep search-sources --help` to configure them. For object-only search, `ep search --query TEXT` and `ep objects search --query TEXT` return the same paginated envelope.

## Schemas And Validation

Use schemas before constructing JSON by hand.

```bash
ep schema show --class Survey
ep schema show --class AgentList
ep schema show --class ScenarioList
ep schema show --class ModelList
ep schema show --class Jobs
ep schema show --class Results
ep schema show --question_type free_text
ep schema show --question_type multiple_choice
ep schema show --question_type linear_scale
```

Validate objects before running them.

```bash
ep validate --file survey.json
ep validate --file jobs.json
ep validate --file results.ep
ep validate --json '{"type":"free_text","question_text":"Say hi"}'
```

For Results, validation checks deserialization and reports the row count and
question names without printing answers. It does not establish that every
expected response is present or that answers are correct; inspect the saved
answers and use study-specific completeness checks for those questions.

For a saved judgment Evaluation, `ep validate --file review.ep --type evaluation` compiles the workload locally and reports the number of result rows, provider requests, and judgments. Restrict the compiled scenario field names with repeated `--allow-scenario-field` options when testing a blinded evaluation.

For a saved `.ep`, `ep validate --file` checks tracked archive files against the committed version that EDSL reopens. A `PACKAGE_CONTENT_MISMATCH` includes the changed paths and commit. Use a native edit command to save the intended revision and validate that copy. JSON output from `ep inspect`, `ep surveys questions`, and `ep surveys show` also reports this discrepancy in `warnings`.

If validation fails, use the JSON error envelope. Do not continue by trying to run the same invalid input.

## Object Formats

The CLI accepts two broad formats:

- JSON serialized objects, usually from `.to_dict()`.
- Git-backed `.ep` packages.

Use `.ep` packages when you need stable files that can be inspected, pushed, pulled, versioned, or reopened. Use JSON for lightweight generated input or one-off tests.

Common object types:

- `Survey`: questions and survey flow.
- `AgentList`: agent traits and instructions.
- `ScenarioList`: scenario data.
- `ModelList`: model selections.
- `Jobs`: complete run specification combining survey, agents, scenarios, and models.
- `Results`: completed run output.

Inspect objects:

```bash
ep inspect survey.ep
ep inspect jobs.ep
ep inspect agents.ep --markdown --page 2 --page-size 5
ep metadata results.ep
```

## Building Inputs

Prefer creating complete `Jobs` objects when possible. They contain the full execution specification.

Common patterns:

```bash
# Run a single ad hoc question.
ep run --question "What is 2+2?" --model gpt-4o --output results.ep

# Run a saved Jobs package.
ep run jobs.ep --output results.ep

# Run a saved Jobs JSON file.
ep run jobs.json --output results.json

# Run from individual components.
ep run --survey survey.json --agent_list agents.json --scenario_list scenarios.json --model gpt-4o --output results.ep

# Use inline JSON for a small generated question.
ep run --json '{"type":"free_text","question_text":"Say hi"}' --output results.ep

# Pipe JSON.
cat jobs.json | ep run --output results.ep
```

For a declarative manifest containing a `runs` list with `job_path`,
`result_path`, and either `prediction_count` or `scenario_count` plus
`model_count`, verify cached results first and explicitly opt into remote work:

```bash
ep run-manifest workflow/jobs/run-manifest.json
ep run-manifest workflow/jobs/run-manifest.json --parallel 3 --execute
```

The first command makes no model calls and reports incomplete runs in its JSON
error details. With `--execute`, complete result packages are reused and partial
packages are preserved before the corresponding job is resumed.

Important replacement rule: component override flags replace the corresponding component in the base job.

- `--agent_list` replaces agents.
- `--scenario_list` replaces scenarios.
- `--model_list` replaces models.
- `--model` replaces models with a single model.
- `--model` and `--model_list` are mutually exclusive.

## Creating Agent Lists

The `ep personas` command group is an alias for `ep agents`. Both operate on the same packages. `ep jobs build`, `ep jobs edit`, and `ep run` accept either `--personas` or `--agents`. Use `ep results select --file results.ep --column persona.age` to select the stored `agent.age` values under the requested label.

Create `AgentList` objects from tabular data.

```bash
ep agents create --from-csv people.csv --output agents.ep
ep agents create --from-csv people.csv --name-field name --instructions instructions.txt --output agents.ep
ep agents create --from-xlsx people.xlsx --sheet Sheet1 --name-field respondent_id --output agents.ep
ep agents create --from-csv people.csv --codebook '{"age":"Age in years"}' --output agents.json
```

To look up or correct a person in a saved panel, use the printed agent name.
The edit receipt reports the previous and saved values for the requested fields.

```bash
ep agents show panel.ep --name 007
ep agents edit-item panel.ep --name 007 --patch '{"traits":{"depot":"East Quay"}}' --output revised.ep
```

Transform existing agent lists:

```bash
ep agents edit-item agents.ep --index 0 --patch '{"traits":{"city":"Boston"}}'
ep agents transform agents.ep --help
```

Use `ep agents create --help` and `ep agents transform --help` for the exact transformation flags.

## Creating Scenario Lists

Create `ScenarioList` objects from CSV, Excel, or image inputs.

```bash
ep scenarios create --from-csv topics.csv --output scenarios.ep
ep scenarios create --from-xlsx topics.xlsx --sheet Sheet1 --output scenarios.ep
ep scenarios create --from-jsonl events.jsonl --filter "not is_preview" --output participants.ep
ep scenarios create --from-image image1.png --from-image image2.png --output image_scenarios.ep
ep scenarios create --from-file blue.pdf --from-file amber.pdf --file-key artwork --output proofs.ep
ep scenarios create --from-csv handoff/placements.csv --file-column artwork --output placements.ep
```

Transform existing scenario lists:

```bash
ep scenarios edit-item scenarios.ep --insert '{"city":"Boston"}'
ep scenarios transform scenarios.ep --help
```

Use `ep scenarios create --help` for supported source types and options.

## Creating And Editing Surveys

Survey commands let agents construct surveys without writing Python.

```bash
ep surveys import-qsf study.qsf --output draft.ep --report import-report.json
ep surveys create --question-type free_text --question-name q0 --question-text "What do you think?" --output survey.ep
ep surveys add-question survey.ep --question-type multiple_choice --question-name q1 --question-text "Pick one." --option A --option B
ep surveys update-question survey.ep q1 --option A --option B --option C
ep surveys update-question survey.ep debrief --interview-guide-file moderator.md --max-turns 3 --output review.ep
ep surveys questions review.ep
ep surveys rename-question survey.ep q0 introduction --output renamed.ep
ep surveys questions survey.ep
ep surveys questions pilot.ep --question day_passes
ep surveys show survey.ep
ep surveys show survey.ep --markdown
ep surveys add-skip-rule survey.ep --question q1 --expression "{{ q0.answer }} == 'skip'"
ep surveys replace-rule survey.ep --question q1 --expression "{{ q0.answer }} in ['skip', 'pass']" --output revised.ep
ep surveys check-paths revised.ep --cases paths.json
ep surveys add-stop-rule survey.ep --question q1 --expression "{{ q1.answer }} == 'done'"
ep surveys add-instruction survey.ep --name response_style --text "Answer as briefly as possible." --before q1
ep surveys set-memory survey.ep --help
ep surveys add-question-group survey.ep --help
ep surveys move-question survey.ep --help
ep surveys drop-question survey.ep --help
```

Use `ep surveys show survey.ep --markdown` to present the questionnaire in a terminal. The same command on Jobs or Results reads the saved survey, including routing, separately from the response rows. Add `--with-question-names` or `--with-question-types` to label the headings. Add `--expand-options` to list every dropdown choice. On success, stdout contains Markdown. On failure, inspect the JSON error envelope.

For an independent judge or other per-question model, use `ep surveys set-question-model survey.ep NAME --service openai --model gpt-4o-mini --system-prompt "Apply the rubric."` and keep the original answer type. Pipe or configure memory for any prior answer the judge needs. Inspect the saved override and rendered prompts with `ep surveys preview-prompt survey.ep NAME --answers '{"q0":"sample answer"}'`. For grouped page directions, check `data.item_order` in `ep surveys show survey.ep`.

Use `ep surveys review survey.ep` only when a local review UI is appropriate for the task.

## Taking A Survey From Study Materials

When you are the respondent, start a private draft and check the study materials as each question arises. The CLI records the answers you supply locally. Use `--respondent human` only for answers supplied by a person.

```bash
ep surveys take survey.ep --draft work.json --respondent coding-agent
ep surveys take survey.ep --draft work.json --answers reply.json
ep surveys take survey.ep --draft work.json -o response.ep
ep results select response.ep --column 'answer.*'
```

Read `data.next` for the prompt, instructions and raw answer schema. Repeat the second command with a fresh JSON object keyed by question name until `data.next` is null, then export. If a value fails validation, check `error.details[0].expected` and resubmit the corrected update. Resume with the first command.

Use `ep jobs take jobs.ep` with the same draft options for a saved schedule. Completing one interview advances to the next, so check `data.interview_index` before answering again. Use `--interview-index` on every call to select just one interview. See the [CLI guide](docs/en/latest/cli.mdx#take-a-survey-locally) for a worked example.

## Creating Model Lists

List models with filters, or create a `ModelList`.

```bash
ep models
ep models --service openai
ep models --search gpt --text --sort input-price
ep models --vision --sort name
ep models --refresh
ep models create --model gpt-4o --output models.ep
ep models create --model gpt-4o --model gpt-4o-mini --output models.ep
ep models create --profile report-review --count 3 --output report-review.models.ep
ep models create \
  --model-spec '{"model":"claude-opus-4-8","service":"anthropic"}' \
  --model-spec '{"model":"gpt-5.4","service":"openai","parameters":{"reasoning_effort":"high"}}' \
  --output models.ep
```

Prefer `--model` on `ep run` for a one-off single model. Create a `ModelList` when the model set is reused or shared. Repeat `--model` when models share configuration; repeat `--model-spec` when services or parameters differ by model. Use `--profile report-review` for a bounded vision-capable panel from distinct providers; it reuses the model-catalog disk cache unless `--refresh` is supplied. Do not write a Python helper merely to construct a heterogeneous `ModelList`.

`ep models` caches the unfiltered Expected Parrot working-model catalog for one
hour and applies service, search, capability, sort, and limit filters locally.
Use `--refresh` only when a newly changed catalog must be fetched immediately.
The `--search` value is a substring, not a shell wildcard.

## Running Jobs

Blocking runs must write completed results to a file. Do not expect completed result rows in stdout.

```bash
ep run jobs.ep --output results.ep
```

The stdout envelope remains small:

```json
{
  "status": "ok",
  "data": {
    "results": [],
    "meta": {
      "input_mode": "path",
      "model_count": 1,
      "agent_count": 1,
      "scenario_count": 1,
      "result_count": 1,
      "n": 1,
      "local": false,
      "saved": {
        "path": "results.ep",
        "format": "ep",
        "object_type": "Results"
      }
    }
  },
  "warnings": []
}
```

Rules:

- `ep run jobs.ep` without `--output` should return `USAGE_ERROR`.
- Use `--output results.ep` for a package.
- Use `--output results.json` for serialized JSON.
- Use `--local` to run EDSL on this machine. Hosted models still call their providers.
- Use `--fresh` to ignore cache.
- Use `--n N` for iterations.
- Use `--progress` only when human-facing progress on stderr is acceptable.

## Background Remote Jobs

Use background mode for long remote work. It submits and returns immediately.

```bash
ep run jobs.ep --background
```

The envelope includes `data.meta.remote_job` when available:

```json
{
  "background": true,
  "job_uuid": "job-uuid",
  "progress_bar_url": "https://...",
  "remote_inference_url": "https://...",
  "remote_cache_url": "https://...",
  "results_uuid": null,
  "results_url": null,
  "error_report_url": null,
  "commands": {
    "status": "ep jobs status job-uuid",
    "results": "ep jobs results job-uuid --output results.ep",
    "errors": "ep jobs errors job-uuid --output error.md"
  }
}
```

Follow up with:

```bash
ep jobs status <job_uuid>
ep jobs results <job_uuid> --output results.ep
ep jobs errors <job_uuid> --output error.md
ep jobs manifest <job_uuid>
ep jobs page <job_uuid> --page 0 --page_size 100
```

To submit and poll in one command:

```bash
ep run jobs.ep --background --wait --poll_interval 10 --timeout 3600 --output results.ep
```

Rules:

- `--background` without `--wait` returns no completed results.
- `--background --output results.ep` is invalid because there is nothing to save yet.
- `--background --wait --output results.ep` is valid; it saves only after completion.
- For later retrieval, use `ep jobs results <job_uuid> --output results.ep`.

## Jobs Commands

For local study design, `ep jobs build` reports the assignment mode and planned interviews per iteration. Pass `--expect-interviews` to catch unintended combinations before writing the job. For one scenario per agent, align the two files in the same respondent order and pair them explicitly.

```bash
ep jobs build --survey survey.ep --agents agents.ep --scenarios scenarios.ep --pair-agents-scenarios --expect-interviews 24 --output jobs.ep
ep jobs preview-prompt jobs.ep clarity --interview-index 0 --expect-text "assigned lesson" --forbid-text "other lesson"
```

Use literal phrases from the study when checking prompts. Each expectation is tested against the selected interview’s system and user text. A count or text mismatch returns a JSON error and exit code 5.

To rehearse with scripted replies before fieldwork, use the saved job's assignment plan. The replies JSON maps question names to raw test-model replies. Use `--expect` for decoded answers. Results include each row's displayed options and answers.

```bash
ep jobs test-case jobs.ep --interview-index 1 --responses replies.json --expect expected.json
ep jobs test-case jobs.ep --all --iterations 4 --responses replies.json -o rehearsal.ep
```

To get Results from paper without Coop, print one reusable version per scenario and read the scanned copies. Each complete copy becomes one Result. Clear marks are decided automatically and explained in comments; `data.needs_people` counts only real conflicts.

```bash
ep jobs export-pdf quiz.ep --title "Unit 3 quiz" --schema paper.json --transcribe-model gpt-4o -o quiz.pdf
ep jobs read-scans quiz.ep scans.pdf --form quiz.pdf --review-survey review-survey.ep -o results.ep
```

Remote job management:

```bash
ep jobs list --status running --page 1 --page_size 20
ep jobs status <job_uuid>
ep jobs wait <job_uuid> --poll_interval 10 --timeout 3600
ep jobs results <job_uuid> --output results.ep
ep jobs errors <job_uuid> --output error.md
ep jobs manifest <job_uuid>
ep jobs page <job_uuid> --page 0 --page_size 100
ep jobs cancel <job_uuid> --yes
ep jobs edit jobs.ep --survey revised.ep --output revised.jobs.ep
ep jobs cost jobs.ep --iterations 3
```

Use `--yes` only when the user explicitly requested the destructive action, such as canceling a job.

## Results Workflow

Operate on saved `Results` files, not inline run output.

```bash
ep results columns --file results.ep
ep results select --file results.ep --column "answer.*" --limit 5
ep results select --file results.ep --column answer.q0 --column agent.age
ep results export results.ep --column "answer.*" --output answers.csv
ep results export results.ep --column answer.q0 --column scenario.topic --output answers.csv
```

Rules:

- Repeat `--column`; do not comma-separate columns.
- `results columns` and `results select` accept `.ep`, `.json`, and `.json.gz`.
- Use `results export` for CSV or other file outputs.
- Keep result-heavy data out of stdout unless a results subcommand intentionally returns a small selected subset.

For respondent counts, use full Humanize event downloads from the same survey. The JSON summary distinguishes people observed, people with complete logs and no match, and people with inconclusive logs.

```bash
ep results event-summary responses.ep --events early.jsonl --events late.jsonl --question route_choice --event map_open --filter "agent.roster_group == 'rider'" -o map-opens.csv
```

For custom analyses of browser events saved by `ep humanize events`, join the original JSON Lines
exports directly. The named table exposes a JSON `record` per line. For example,
`json_extract(events.record, '$.response_uuid')` joins to `[agent.response_uuid]`.
Use a left join from eligible respondents to retain people with no events.

```bash
ep results sql responses.ep --table events events.jsonl --query-file analysis.sql --output report.csv
```

## Models

Discover available models and capabilities:

```bash
ep models
ep models --service openai
ep models --search gpt
ep models --vision
ep models --no-vision
ep models --text
ep models --no-text
```

Use `--model` for a single model override on `ep run`. Use `--model_list` when you need a serialized `ModelList`.

## Costs

Estimate job cost with `jobs cost`, and record estimated or actual costs in a JSONL ledger with `costs log`.

```bash
ep jobs cost jobs.ep --iterations 3
ep costs log --output costs.jsonl --estimated 1.25 --model gpt-4o --agents 10 --questions 5
ep costs log --output costs.jsonl --actual-from results.ep --note "pilot run"
```

Use cost commands before launching large remote jobs when spend matters.

## Remote Object Workflow

Expected Parrot-backed operations are exposed as top-level task commands. There is no separate user-facing `ep coop` command.

```bash
ep search --query "economics" --page 1 --page_size 20
ep clone <owner>/<alias> --path shared_object.ep
ep metadata shared_object.ep
ep update-metadata shared_object.ep --description "Updated" --visibility public
ep shared shared_object.ep
ep share shared_object.ep --user collaborator@example.com --role edit
ep share shared_object.ep --org --role view
ep unshare shared_object.ep --user collaborator@example.com
ep unshare shared_object.ep --org
ep transfer shared_object.ep --to new-owner@example.com
ep push shared_object.ep
ep pull shared_object.ep
ep log shared_object.ep --oneline
ep edit survey.ep
ep delete shared_object.ep --yes
```

`ep edit survey.ep` pushes the package to Coopr before opening the collaborative
editor. After saving in the browser, run `ep pull survey.ep` to sync the remote
survey back into the package. Coopr browser login and edit permissions apply.

Use `delete --yes` only when explicitly requested by the user.

`ep push` pushes a `.ep` to Coop first; Coop picks the object's uuid, the `.ep` records it as `object_uuid` in its manifest, and Coop hands out the object's git repo, `obj-<uuid>`, creating it empty if it has none yet. The package history then goes to that repo. `ep clone` takes a repo URL, uuid, or owner/alias, and clones the repo with its history when you can read it, adding no commit. `ep pull` fast-forwards from the repo, then checks Coop. A survey that already has its repo is pushed to git first, then to Coop, and gets Coop's newer versions only through the repo, on `ep pull` or on opening it (a copy with unpushed work is left as it is, with a warning), and `ep push` stops (`PUSH_STOPPED`) when Coop or the repo has something the package lacks, and says what to do. After `COOP_PUSH_ERROR` the repo has the survey, and the message says what is still to do on Coop: run the same command again, or change an option that Coop refused. When `ep pull` cannot tell that it got the newest version, it still exits 0; check `warnings`. For plain `git` against the git host, `ep auth setup-git` installs `ep` as git's credential helper for it (`--unset` removes it).

The same commands can be reached under `ep objects`:

```bash
ep objects search --query "economics"
ep objects metadata shared_object.ep
ep objects push shared_object.ep
```

## Auth And Profiles

Check authentication before remote operations:

```bash
ep auth status
ep check
ep balance
ep balance alert
ep credits
ep profile
ep settings
```

Login or configure credentials only when the user asks for it or when remote execution is clearly required:

```bash
ep auth login --api_key "$EXPECTED_PARROT_API_KEY"
```

Never print API keys. `ep info` and auth commands should redact credential values.

Profiles:

```bash
ep profiles list
ep profiles current
ep profiles show <name>
ep profiles set <name>
```

Use profiles when the task explicitly involves switching Expected Parrot environments or credentials.

## Humanize Workflow

Use `humanize` to create and manage human survey workflows.

```bash
ep humanize create --survey survey.ep --name "Customer interview"
ep humanize create --survey survey.ep --schema humanize.json
ep humanize create --jobs jobs.ep --scenario_method randomize
ep humanize list --page 1 --page_size 20
ep humanize status <human_survey_uuid>
ep humanize responses <human_survey_uuid> --output responses.ep
ep humanize responses <human_survey_uuid> --include-partial --output responses.ep
ep humanize qr <human_survey_uuid> --output qr.png
ep humanize preview --survey survey.ep --schema humanize.json
```

Schema and customization:

```bash
ep humanize schema validate --survey survey.ep --schema humanize.json
ep humanize schema patch <human_survey_uuid> --schema schema_patch.json
ep humanize css patch <human_survey_uuid> --file style.css
```

Logos and the image library:

```bash
ep humanize assets upload lab_logo.png
ep humanize assets list --page 1 --page_size 20
ep humanize assets get <asset_uuid> --output logo.png
ep humanize assets delete <asset_uuid>
ep humanize schema set <human_survey_uuid> --logo-asset <asset_uuid> --logo-alt "Acme Research logo"
ep humanize schema set <human_survey_uuid> --logo-file lab_logo.png --logo-alt "Acme Research logo"
ep humanize schema set <human_survey_uuid> --logo-position center
ep humanize schema set <human_survey_uuid> --clear-logo
```

Respondents, deliveries, schedules, and callbacks:

```bash
ep humanize respondents <human_survey_uuid> --page 1 --page_size 50
ep humanize agent-list get <human_survey_uuid>
ep humanize agent-list patch <human_survey_uuid> --delivery_map delivery_map.json
ep humanize agent-access get <human_survey_uuid>
ep humanize agent-access patch <human_survey_uuid> --enabled --participation_mode autonomous --instructions "Keep free-text answers to one or two sentences, and use the comment box to flag any answer that's an estimate."
ep humanize agent-access patch <human_survey_uuid> --question_instructions "improvements=Name at least one specific change, not a general comment." --clear_question job
ep humanize agent-access patch <human_survey_uuid> --config agent_access.json
ep humanize deliveries create <human_survey_uuid> --name "Initial invite"
ep humanize deliveries list <human_survey_uuid>
ep humanize deliveries tasks <human_survey_uuid> <delivery_uuid>
ep humanize deliveries wait <human_survey_uuid> <delivery_uuid> --timeout 60
ep humanize schedules create-one-time <human_survey_uuid> --name "Invite" --run_at 2026-07-05T12:00:00Z
ep humanize schedules create-cron <human_survey_uuid> --name "Weekly" --cron_expression "0 9 * * MON" --timezone America/New_York --max_jobs 4
ep humanize callbacks create <human_survey_uuid> --name "Transcript" --type human_survey_respondent.completed
ep humanize callbacks list <human_survey_uuid>
```

Rules:

- `humanize create` accepts either `--survey` or `--jobs`.
- Use `--survey` when starting from a survey package.
- Use `--jobs` when the package includes agents or scenarios.
- Jobs used for humanize must not include models.
- Jobs with scenarios require `--scenario_method`.
- `schema create` accepts `--logo-asset` only; it makes no server calls, so upload with `humanize assets upload` first.
- `schema set` also accepts `--logo-file`, which uploads the image and applies it in one step.
- `--logo-asset` and `--logo-file` are mutually exclusive.
- Setting a new logo requires `--logo-alt` or `--logo-decorative`, because alt text is required.
- `--clear-logo` removes the logo and cannot be combined with the other logo flags.
- Uploading a file already in the library returns the existing asset with `deduplicated: true`.

## Asking The Current User

In a host supporting `edsl.user-input.v1`, administer a local Survey through its
question cards without publication or model inference:

```bash
ep ask brief.ep --output brief.answers.json
```

The CLI remains noninteractive: it returns `status: ok` and
`data.state: awaiting_user`. The host collects the human's answers and resumes
the agent. Answers are keyed by question name and checkbox values stay arrays.
The JSON receipt retains the frozen Survey, its hash, skipped names and an
answered/cancelled status; it is not a Results object. Read it before continuing.
No host yields `USER_INPUT_UNAVAILABLE`. Unsupported survey features yield a
validation error. The initial renderer supports static free text, multiple
choice, and checkbox questions only, without routing, memory, randomization,
sampling, shared-state steps or probabilistic responses. Choice answers use
the displayed labels, including when questions configure answer enumeration.
Hosts can retry the same completed response safely; conflicting responses are
rejected, and retries cannot clear a newer pending survey.

Host adapters use the public CLI without importing Python helpers:

```bash
ep user-input pending
ep user-input respond --file response.json
ep user-input respond --file - < response.json
```

Both commands use `EP_USER_INPUT_DIR`, with an optional `--directory PATH`
override. `pending` returns `data.state` (`awaiting_user` or `idle`) and
`data.request` (the frozen request or null). `respond` also accepts `--json`
instead of `--file`; submit only answers collected from the user. See the
[host adapter contract](harnesses/user-input.md) for the response schema,
cancellation, retries and session lifecycle.

## Opening Objects

Use `ep open` for local HTML inspection. It may open a browser depending on flags and environment.

```bash
ep open survey.ep
ep open jobs.ep
ep open results.ep
```

In automation, prefer generated file paths or metadata from the JSON response over assuming a browser opened.

For non-browser package inspection:

```bash
ep inspect survey.ep
ep unpack survey.ep
ep unzip survey.ep
```

`ep unzip` is an alias for `ep unpack`.

## Pagination

Paginated commands include:

- `ep search`
- `ep jobs list`
- `ep humanize list`
- some `humanize` subcommands such as respondents and deliveries

Always pass explicit pagination in automation:

```bash
ep search --query "climate" --page 1 --page_size 50
ep jobs list --page 1 --page_size 50
ep humanize list --page 1 --page_size 50
```

Read returned pagination metadata such as `page`, `page_size`, `returned_count`, `total_pages`, and `total_count` when present.

## Error Handling

Common error classes:

- `USAGE_ERROR`: bad flags, missing input, conflicting options, or an invalid workflow.
- `INVALID_JSON`: malformed JSON input.
- `VALIDATION_ERROR`: JSON shape is parseable but not a valid EDSL object or question.
- `FILE_NOT_FOUND`: path does not exist.
- `AUTH_ERROR`: credentials are missing or invalid.
- `RUN_ERROR`: job construction or execution failed.
- `REMOTE_ERROR`: remote API operation failed.

Agent response pattern:

1. Parse stdout JSON.
2. If `status == "error"`, report `error.code`, `error.message`, and `error.suggestion`.
3. Do not retry blindly unless the suggestion is deterministic and safe.
4. For validation errors, run `ep validate` or `ep schema show`.
5. For remote errors, check `ep auth status`, `ep jobs status`, or retry only if the operation is idempotent.

## Recommended Agent Workflows

Run a prepared job and inspect answers:

```bash
ep validate --file jobs.ep
ep run jobs.ep --output results.ep
ep results columns --file results.ep
ep results select --file results.ep --column "answer.*" --limit 5
```

Submit a long remote job:

```bash
ep run jobs.ep --background
ep jobs status <job_uuid>
ep jobs results <job_uuid> --output results.ep
```

Create a quick smoke-test result:

```bash
ep run --question "Return the word ok." --model test --output smoke-results.ep
ep results select --file smoke-results.ep --column "answer.*"
```

Debug an input file:

```bash
ep validate --file input.json
ep schema show --class Jobs
ep inspect input.ep
```

## Do And Do Not

Do:

- Use `ep --help` and `ep <command> --help`.
- Use schemas before generating JSON.
- Save completed run results with `--output`.
- Use background mode for long remote jobs.
- Fetch remote results with `ep jobs results`.
- Repeat `--column` for multiple result columns.
- Keep destructive commands behind explicit user intent.

Do not:

- Expect `ep run` to print completed results inline.
- Parse progress text from stdout.
- Use `--background --output` without `--wait`.
- Guess serialized object shape.
- Print or expose API keys.
- Call `delete --yes` or `jobs cancel --yes` unless the user explicitly asked for deletion/cancellation.
