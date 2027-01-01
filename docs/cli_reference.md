# EDSL CLI Reference

The `edsl` command is designed for agent and script use: stdout is a single JSON document, commands do not prompt, and errors use a consistent envelope.

## Capture a Research Agent session

List sessions, choose an idle session, and capture its visible conversation and
workspace files into a portable, Git-backed `ResearchAgentSession`.

```bash
ep research-agent sessions --filter all --page 1 --page-size 20
ep research-agent capture SESSION_UUID -o pretesting.ep --description "Survey pretesting decisions"
ep inspect pretesting.ep
ep open pretesting.ep
```

The local reader shows the ordered turns, offers the original Markdown transcript
as a download, and lets you download each captured file. It works offline.
In Python, `ResearchAgentSession.load("pretesting.ep")` exposes `.messages`,
`.transcript` and `.files` (a `FileTree`). Capture into the same package after a
later turn to add a revision. Use `ep open pretesting.ep --ref HEAD~1` to read
the previous snapshot.

On Expected Parrot, you can publish the snapshot privately, share it with a
teammate, and find it in the object catalog once your server supports session objects.

```bash
ep push pretesting.ep --alias pretesting --visibility private
ep share pretesting.ep --user teammate@example.org --role comment
ep objects search --type research_agent_session --query pretesting --page 1 --page_size 20
ep unshare pretesting.ep --user teammate@example.org
```

The default catalog description contains the session title and capture description.
Sharing grants access to the published object, its transcript and files. The live
session retains its own access settings. Unsharing revokes hosted access. A
teammate who cloned or downloaded a copy can still read that copy.

## Envelope

Success:

```json
{
  "status": "ok",
  "data": {},
  "warnings": []
}
```

Error:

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

## Top-Level Commands

```text
edsl run
edsl validate
edsl models
edsl docs
edsl skills
edsl collections
edsl knowledge
edsl playbooks
edsl search
edsl clone
edsl push
edsl pull
edsl metadata
edsl update-metadata
edsl shared
edsl share
edsl unshare
edsl delete
edsl open
edsl results
edsl jobs
edsl humanize
edsl auth
edsl balance
edsl profile
edsl settings
edsl schema
edsl info
```

There is no user-facing `edsl coop` command. Expected Parrot-backed operations are exposed directly through task-oriented commands such as `search`, `push`, `pull`, `jobs`, `humanize`, `research-agent`, and `metadata`.

`edsl info` includes configuration diagnostics but redacts credential values such as API keys.

## Bundled Skills

EDSL ships version-matched implementation guidance that can be listed, searched,
displayed with its linked references, or copied to a harness directory:

```bash
ep skills list
ep skills list --routing --human
ep skills search survey
ep skills search loop_over --snippets --human
ep skills show edsl-surveys
ep skills show edsl-human-survey --reference references/humanize-schema.md
ep skills show <skill-name> --script scripts/<script-file>
ep skills show edsl-surveys --html
ep skills install --target ./skills
ep skills install --target ./.agents/skills --skill expectedparrot
ep skills install --target ./skills --skill expectedparrot --skill edsl-surveys
```

`ep skills show` prints the skill or reference as Markdown, with the commands for its linked references at the end; add `--json` for the JSON envelope. Unlike most `ep` commands, it defaults to Markdown because its output is guidance to read. `--human` is still accepted and changes nothing. `ep skills show --html` uses Pandoc to render the skill and its linked local
references into one temporary page, then opens that page in the default browser.
`ep skills list --routing` returns each skill's name, description, tags, linked
reference paths, bundled script paths, and exact commands to fetch them. Skill
search also searches bundled script text. Repeat `--skill <name>` to install
selected skills; without it, `ep skills install` copies every bundled skill.
Use `ep skills show <name> --script <path>` to retrieve script source through
the CLI. Installation copies complete selected bundles; it does not run scripts.
`--executable <path>` records an `ep` path in each copied `SKILL.md`, for agents
whose shell PATH lacks it. A copy replaces links in the target that point into
the same EDSL installation, and installing `expectedparrot` removes an earlier
`edsl-harness` copy or link. `edsl-harness` still works as a name for the router.

## Playbooks

Playbooks are reusable EDSL `Prompt` objects stored on Expected Parrot. The
CLI caches catalog metadata locally for five minutes; `--refresh` forces a
fresh catalog fetch. Prompt bodies are fetched only when selected. A routing
view returns compact metadata and a ready-to-run fetch command:

```bash
ep playbooks list
ep playbooks list --routing
ep playbooks list --namespace ep --routing --refresh
ep playbooks search "customer interview" --namespace ep --page-size 5
ep playbooks search "interview-guide" --namespace johnjhorton
ep playbooks show alice/interview-guide
ep playbooks show alice/interview-guide --output - > interview-guide.md
ep playbooks show alice/interview-guide --output interview-guide.json
ep playbooks push interview-guide.md --alias interview-guide --description "Interview guide"
ep playbooks update alice/interview-guide interview-guide.md
```

`--namespace mine` searches playbooks owned by or shared with the current
account. `--namespace ep` searches the public EP catalog. A username such as
`--namespace johnjhorton` searches that owner's accessible playbooks.

Search checks aliases, owner names, and descriptions locally and marks the
matched field. JSON snapshots include the versioned Prompt and Coop metadata;
they can be reviewed locally, then passed to `push` to create or `update` to
replace an existing playbook's content. `push` creates by default; `--force`
explicitly overwrites an existing playbook with the same alias. `show --output
-` emits only raw prompt text for piping. Without `--output`, `show` returns
prompt text and metadata in the JSON envelope.

## Collections

Collections are local `.ep` packages containing ordered, typed UUID references
to objects stored on Expected Parrot. They do not embed member content or
change member permissions. Use `ep collections --help` and the subcommand help
for the installed options.

```bash
ep collections create --name "Study materials" --purpose "Survey and prompt references." --output study-materials.ep
ep collections add study-materials.ep "$SURVEY_UUID" --type survey
ep collections add study-materials.ep "$PROMPT_UUID" --type prompt
ep collections show study-materials.ep
ep collections metadata study-materials.ep
ep collections remove study-materials.ep "$PROMPT_UUID" --type prompt
ep push study-materials.ep --alias study-materials --description "Survey and prompt references for the study." --visibility private
ep clone "$COLLECTION_UUID" --path study-materials-copy.ep
ep pull study-materials-copy.ep
```

Use the UUIDs returned by `ep push` or shown by `ep metadata`; each reference
also needs the correct `--type`. Set `SURVEY_UUID` and `PROMPT_UUID` to those
UUIDs. `metadata` looks up current metadata for every member without fetching
object contents and requires access to each member.
`from-search` builds a collection from one result page, so check its pagination
metadata and warnings. Set `COLLECTION_UUID` to the UUID returned by `ep push`
before running the clone example. Collection visibility does not change member
visibility.
See [Collections](/en/latest/collections) for a complete guide and a search
example.

## Knowledge bases

A knowledge base is an evidence-backed, versioned record of facts about entities. Each
fact is a typed claim that cites its evidence (source, verbatim excerpt,
retrieval date) and says when it was true. Nothing is overwritten: when a value
changes, `end` the old claim and `record` the new one; `supersede` corrects a
wrong claim and `retract` withdraws one. Earlier values and beliefs stay in the
history, and `records` can show any date.

You can keep a knowledge base in one `.ep` file. Every command takes it with `--path` (or
`EP_KNOWLEDGE`); each write is saved into the file as a new version, and a read
adds nothing. `--snapshot FILE` keeps a copy of the source (saved page, PDF, API
response) inside the knowledge base with its evidence.

```bash
ep knowledge init acme.ep --name "Acme research"
export EP_KNOWLEDGE=acme.ep
ep knowledge kind Company
ep knowledge entity Company Acme
ep knowledge question employees --for Company --type Int --label Employees
ep knowledge record --subject Acme --question employees --value 12 --valid-from 2026-01-01 \
  --source-title "Acme profile" --source-type web --url https://example.com/acme \
  --retrieved-at 2026-01-02 --excerpt "Acme has 12 employees." --snapshot acme-profile.html \
  --idempotency-key acme-employees-1
ep knowledge records --kind Company
ep knowledge end "$CLAIM_ID" --valid-to 2026-06-01 --reason "Headcount changed"
ep knowledge record --subject Acme --question employees --value 15 --valid-from 2026-06-01 \
  --source-title "Hiring post" --source-type web --url https://example.com/jobs \
  --retrieved-at 2026-06-02 --excerpt "We are now 15 people."
ep knowledge records --kind Company --valid-at 2026-03-01
ep knowledge snapshot "$EVIDENCE_ID" -o acme-profile.html   # the source copy, byte for byte
ep knowledge log acme.ep                                     # one version per write
ep knowledge export --format agent-list --kind Company --output acme-agents.ep
ep knowledge export --format html --output acme.html   # self-contained explorer; click a value for its evidence
ep knowledge doctor
```

For many writes in a row, a directory is faster: `ep knowledge unpack acme.ep acme`,
work with `--path acme`, then `ep knowledge pack acme.ep -m "message"` to save one
version. `unpack --ref HEAD~1` restores an older version.
Retried writes with the same `--idempotency-key` write nothing new. `records`
and EDSL exports show what is true now: `--valid-at DATE` shows another date,
`--known-at DATE` shows only what had been recorded by then, and `--any-time`
ignores claim dates. Two claims valid at the same time show as a list and appear
in `conflicts` until one is ended or superseded. Set `CLAIM_ID` and `EVIDENCE_ID`
from `ep knowledge claims`.

The earlier Dossier preview used different names. Use `ep knowledge`,
`EP_KNOWLEDGE` and `from edsl import KnowledgeBase` with existing files.
Opening a directory preserves its layout. Saving a new version of an older
`.ep` file keeps the earlier commits readable.

Pushing knowledge bases to Expected Parrot is not supported yet.

In Python:

```python
from edsl import KnowledgeBase

kb = KnowledgeBase("Acme research", path="acme")
kb.kind("Company")
kb.entity("Company", "Acme")
kb.question("employees", "Company", "Int")
kb.record("Acme", "employees", 12, valid_from="2026-01-01", source_title="Acme profile",
         source_type="web", url="https://example.com/acme", retrieved_at="2026-01-02",
         excerpt="Acme has 12 employees.")
kb.records("Company")          # [{'entity_id': ..., 'entity_name': 'Acme', 'employees': 12}]
kb.records("Company", valid_at="2026-03-01", known_at="2026-03-15")
kb.git.save("acme.ep", "First pass")
kb.kind("Market")
kb.git.save("acme.ep", "Add markets")
KnowledgeBase.git.load("acme.ep", ref="HEAD~1")
```

## Documentation Search

`ep docs` reads the currently published EDSL documentation from Mintlify. Public
search and Markdown retrieval do not require Mintlify credentials. The default
output is a JSON envelope; use `--human` to print Markdown or readable search
results directly to the terminal. Search returns a compact list of pages with
short excerpts; use `ep docs page` when you need the full content.

```bash
ep docs search "scenario list"
ep docs search "scenario list" --limit 3 --human
ep docs search "scenario list" --human
ep docs index --human
ep docs page scenarios --human
```

Use `ep docs index` to find page paths. For `ep docs page`, omit the `en/latest/`
prefix from the index path; the `.md` suffix is optional. Documentation is
fetched from the published site, so its content may be newer than the installed
EDSL version.

## Local OpenAI-compatible Models

Create a portable model list for llama.cpp, Ollama, LM Studio, vLLM, SGLang, or another OpenAI-compatible server:

```bash
ep models create \
  --service openai_compatible \
  --model local-model \
  --base-url http://127.0.0.1:11434/v1 \
  --output local-models.ep
```

Run it without remote inference:

```bash
ep run \
  --question "Reply with ok." \
  --model_list local-models.ep \
  --local \
  --max-concurrency 4 \
  --api-timeout 300 \
  --output results.ep
```

Use `--api-key-env NAME` for an authenticated endpoint. Only the environment-variable name is serialized. See [Local OpenAI-compatible models](/en/latest/local_openai_compatible) for the full guide.

## Remote Object Workflow

```bash
edsl search --query "economics" --page_size 100
edsl clone <owner>/<alias> --path shared_object.ep
edsl metadata shared_object.ep
edsl update-metadata shared_object.ep --description "Updated" --visibility public
edsl shared shared_object.ep
edsl share shared_object.ep --user collaborator@example.com
edsl unshare shared_object.ep --user collaborator@example.com
edsl push shared_object.ep
edsl pull shared_object.ep
edsl delete shared_object.ep --yes
```

`delete` requires `--yes`.

Objects that have no `.ep` package format, such as prompts, are pushed from a `.json` or `.json.gz` file instead. Each push creates a new object:

```bash
edsl push prompt.json --alias research-brief --visibility private
edsl inspect prompt.json
```

## Record local survey answers

`ep surveys take` and `ep jobs take` record answers supplied by a person or coding agent without model calls. See the [worked example](en/latest/cli.mdx#take-a-survey-locally) for a survey you can build from scratch.

| Input | Interviews by default |
| --- | --- |
| `ep surveys take survey.ep` | One interview |
| Add `--agents people.ep` or `--scenarios places.ep` | One per list entry |
| Supply both lists with a Survey | Every agent and scenario combination |
| `ep jobs take jobs.ep` | The saved assignment schedule, including pairings |

Use `--interview-index N` to select a single zero-based interview. Repeat that selection and the same inputs when resuming or exporting. Older drafts that cover only the first interview of a larger job require `--interview-index 0`.

```bash
ep jobs take jobs.ep --draft work.json --respondent coding-agent
ep jobs take jobs.ep --draft work.json --answers reply.json
ep jobs take jobs.ep --draft work.json -o responses.ep
ep results select responses.ep --column 'answer.*'
```

Repeat the second command with fresh answers until `data.next` is null, then export. Keep the draft private.

| Option | Behavior |
| --- | --- |
| `--respondent` | Records `coding-agent`, `human` or `unspecified` (default). A draft retains its original label. |
| `--draft FILE.json` | Starts or resumes a draft. Omit `--answers` to inspect progress. |
| `--answers FILE` | With a draft, submit one JSON object keyed by question name for the current interview. Use `-` to read stdin. Repeating a name replaces its answer. |
| `--clear NAME` | Withdraw an answer in the current interview. Repeat for several names. |
| `-o FILE` | Write a new Results file in assignment order. Export the draft in a separate call from the last update. |
| `--partial` | Export completed interviews and a started interview, omitting untouched interviews. Answers needed for routing remain required. |

Read `data.next.instructions`, any `respondent_instructions`, `answer_schema`, `constraints` and `response_instructions` before answering. Use the raw value the schema requests, including a numeric code when required. If a value fails validation, inspect `error.details[0].errors` and `error.details[0].expected`. The entire update is rejected with exit code 5.

On multi-interview drafts, `data.updated_interview_index` identifies the row just changed. `data.interview_index` identifies the row now displayed. Finishing a row advances automatically. Track `data.completed_interviews` against `data.planned_interviews`.

For direct export without a draft, supply one object for a single interview or an array in assignment order for multiple interviews. For a two-interview job with one numerical question named `count`, use the following command.

```bash
echo '[{"count":20},{"count":28}]' | ep jobs take jobs.ep --answers - --respondent coding-agent -o responses.ep
```

## Ask about a manuscript and figures

Put the manuscript and figures in a dedicated folder. Check every file before capture. A remote job includes the whole snapshot, even files hidden in the write-up or absent from its links. A question that renders `{{ scenario.file_tree }}` gets named text sections and numbered binary attachments. Use a model that accepts the image formats in the tree.

```bash
ep file-trees create packet -o paper.ep -m "Paper and one figure"
ep surveys create --question-type free_text --question-name review --question-text 'Assess the method in {{ scenario.file_tree }}' -o survey.ep
ep jobs build --survey survey.ep --file-tree paper.ep -o review.ep
ep jobs preview-prompt review.ep review --expect-files 1
```

Inspect `data.user_prompt` and `data.attachments` locally. The example expects one image. For a single question, you can also run directly once sharing and inference are authorized.

```bash
ep run --question 'Assess the method in {{ scenario.file_tree }}' --name review --file-tree paper.ep --model MODEL_ID --results_description "Methods review" -o results.ep
```

Both commands use the local committed snapshot as a single scenario with the key `file_tree`. This replaces any saved scenarios for that run. Use `--scenarios` instead for a ScenarioList. Use a separate output path to preserve the original package.

## Rehearse a saved job

A researcher assigns 16 employees to two versions of a survey. One version shows four activities, the other five. Each employee should report only a count. Check the saved schedule and look up an interview index for each arm.

```bash
ep jobs variants study.ep --group-by scenario.arm --unique-by agent.name --expect-interviews 16
```

Without `--group-by`, the command lists the assignment fields available throughout the schedule. Each group reports its assignment values, size and first interview index. Check the arm sizes against the design. Use `scenario.employee_id` when the respondent ID lives on the scenario. Repeat `--unique-by` for a composite key such as panelist and case. These checks cover the observed IDs. Confirm membership against the intended roster separately when required. Group on all fields that define the versions of interest.

For example, if the short arm starts at interview 3 and the long arm at interview 0, check both prompts and both boundaries.

```bash
ep jobs preview-prompt study.ep count --interview-index 3 --expect-comments false --forbid-text "explain"
ep jobs preview-prompt study.ep count --interview-index 0 --expect-comments false --forbid-text "explain"
ep jobs test-case study.ep --interview-index 3 --responses '{"count":4}' --expect '{"count":4}'
ep jobs test-case study.ep --interview-index 3 --responses '{"count":5}' --expect-rejection count
ep jobs test-case study.ep --interview-index 0 --responses '{"count":5}' --expect '{"count":5}'
```

Use the expected answer type for your question. String labels on a multiple-choice count return a string. When only whole totals are valid, also try `--responses '{"count":2.5}' --expect-rejection count`. Answer repair can accept a reply by converting it to an allowed value. The rejection check requires an answer-validation failure on the named question. An accepted answer, skipped question, or unrelated interview error fails the check. The comment flag checks the question setting. Read the rendered prompts for custom wording and inspect retained raw responses when disclosure matters. These commands exercise local EDSL model interviews.

## Remote Jobs

```bash
edsl run jobs.ep --background
edsl run jobs.ep --background --wait
edsl run jobs.ep --background --wait --poll_interval 10 --timeout 3600 --output results.ep
edsl jobs list --status running --page_size 100
edsl jobs status <job_uuid>
edsl jobs results <job_uuid> --output results.ep
edsl jobs errors <job_uuid> --output error.md
edsl jobs manifest <job_uuid>
edsl jobs page <job_uuid> --page 0 --page_size 100
edsl jobs cancel <job_uuid> --yes
edsl jobs cost jobs.ep --iterations 3
```

`jobs cancel` requires `--yes`.

`edsl run --background` submits the job to remote inference and returns immediately with `meta.remote_job.job_uuid`, progress URLs, and follow-up commands. Fetch completed results later with:

```bash
edsl jobs results <job_uuid> --output results.ep
```

Use `--wait` to submit the remote job, poll until it reaches a terminal status, and save completed results when `--output` is provided.

## Humanize

```bash
edsl humanize create --survey survey.ep --name "Customer interview"
edsl humanize create --survey survey.ep --schema humanize.json
edsl humanize create --jobs jobs.ep --scenario_method randomize
edsl humanize list --page 1 --page_size 20
edsl humanize status <human_survey_uuid>
edsl humanize responses <human_survey_uuid> --output responses.ep
edsl humanize responses <human_survey_uuid> --include-partial --output responses.ep
edsl humanize qr <human_survey_uuid> --output qr.png
edsl humanize preview --survey survey.ep --schema humanize.json
edsl humanize schema validate --survey survey.ep --schema humanize.json
edsl humanize schema patch <human_survey_uuid> --schema schema_patch.json
edsl humanize css patch <human_survey_uuid> --file style.css
edsl humanize assets upload lab_logo.png
edsl humanize assets list --page 1 --page_size 20
edsl humanize assets get <asset_uuid> --output logo.png
edsl humanize assets delete <asset_uuid>
edsl humanize schema set <human_survey_uuid> --logo-asset <asset_uuid> --logo-alt "Acme Research logo"
edsl humanize schema set <human_survey_uuid> --logo-file lab_logo.png --logo-alt "Acme Research logo"
edsl humanize schema set <human_survey_uuid> --clear-logo
edsl humanize schema set <human_survey_uuid> --javascript rating:question.ready=rating.js
edsl humanize schema set <human_survey_uuid> --clear-javascript rating
edsl humanize custom-js-access
edsl humanize email-access
edsl humanize respondents <human_survey_uuid> --page 1 --page_size 50
edsl humanize respondents <human_survey_uuid> --all --status in_progress,completed
edsl humanize respondents <human_survey_uuid> --updated-since 2026-06-01T12:00:00Z
edsl humanize respondents <human_survey_uuid> --link-expired
edsl humanize expire-links <human_survey_uuid> --agent-index 3 --agent-index 5
edsl humanize reopen-links <human_survey_uuid> --respondent <respondent_uuid>
edsl humanize events <human_survey_uuid> --limit 50
edsl humanize events <human_survey_uuid> --all --output events.jsonl
edsl humanize events <human_survey_uuid> --all --after <next_cursor> --output new.jsonl
edsl humanize events <human_survey_uuid> --count
edsl humanize agent-list get <human_survey_uuid>
edsl humanize agent-list patch <human_survey_uuid> --delivery_map delivery_map.json
edsl humanize agent-access get <human_survey_uuid>
edsl humanize agent-access patch <human_survey_uuid> --enabled --participation_mode autonomous --instructions "Keep free-text answers to one or two sentences, and use the comment box to flag any answer that's an estimate."
edsl humanize agent-access patch <human_survey_uuid> --question_instructions "improvements=Name at least one specific change, not a general comment." --clear_question job
edsl humanize agent-access patch <human_survey_uuid> --config agent_access.json
edsl humanize deliveries create <human_survey_uuid> --name "Initial invite"
edsl humanize deliveries create <human_survey_uuid> --name "Owner notice" --owner-email-template owner_response_received
edsl humanize deliveries list <human_survey_uuid>
edsl humanize deliveries tasks <human_survey_uuid> <delivery_uuid>
edsl humanize deliveries wait <human_survey_uuid> <delivery_uuid> --timeout 60
edsl humanize schedules create-one-time <human_survey_uuid> --name "Invite" --run_at 2026-07-05T12:00:00Z
edsl humanize schedules create-cron <human_survey_uuid> --name "Weekly" --cron_expression "0 9 * * MON" --timezone America/New_York --max_jobs 4
edsl humanize callbacks create <human_survey_uuid> --name "Transcript" --type human_survey_respondent.completed
edsl humanize callbacks create <human_survey_uuid> --name "Started" --type human_survey_respondent.started --webhook-url https://example.org/hooks/survey
edsl humanize callbacks list <human_survey_uuid>
edsl humanize prolific list <human_survey_uuid>
edsl humanize prolific get <human_survey_uuid> <study_id>
edsl humanize prolific update <human_survey_uuid> <study_id> --config study-patch.json
edsl humanize prolific pause <human_survey_uuid> <study_id>
edsl humanize prolific resume <human_survey_uuid> <study_id>
edsl humanize prolific stop <human_survey_uuid> <study_id> --yes
edsl humanize prolific delete <human_survey_uuid> <draft_study_id> --yes
```

`edsl humanize create` accepts either `--survey` or `--jobs`. Use `--survey survey.ep` when starting from a survey package. Use `--jobs jobs.ep` when the package already includes agents or scenarios; jobs used for humanize must not include models. Jobs with scenarios require `--scenario_method`.

`edsl humanize list` is paginated and echoes `page`, `page_size`, and `returned_count`.

`edsl humanize assets` manages the image library a survey's logo is drawn from. Upload once and reference the asset uuid with `--logo-asset`, or pass `--logo-file` to `edsl humanize schema set` to upload and apply in one step. `edsl humanize schema create` accepts `--logo-asset` only, because it makes no server calls. Setting a new logo requires `--logo-alt` or `--logo-decorative`.

`edsl humanize schema create` and `edsl humanize schema set` take `--javascript QUESTION:HOOK=FILE` to attach a JavaScript file to a question's hook, for example `--javascript rating:question.ready=rating.js`; `question.ready` is the only hook today. `edsl humanize schema set` also takes `--clear-javascript QUESTION` to remove a question's JavaScript. Custom JavaScript is available on approved accounts only; check with `edsl humanize custom-js-access`. `edsl humanize events` returns the events a survey's scripts logged, oldest first, one batch at a time (`--limit`, at most 200); `--all` fetches every batch and requires `--output` (`.json` or `.jsonl`), so a whole log is written to a file rather than printed. Every result carries `next_cursor`: pass it as `--after` to get only newer events. Fetching only new events can occasionally miss one that was still being saved, so use it to check a survey while it collects, and download the full log for analysis once fielding has ended, at least an hour after the last response. `--count` returns how many events the survey has without fetching any.

Emailing respondents, and any manual or scheduled send, is available on approved accounts only; check with `edsl humanize email-access`. Callbacks that only email the survey owner don't need approval.

Delivery, schedule, and callback commands accept optional `--routes` JSON files where supported. A route file may be a single route object or a list of route objects. Simple routes can also be created with helper flags such as `--owner-email-template owner_response_received` or `--respondent-email-template respondent_invitation`.

`edsl humanize prolific update --config` takes a JSON object containing only the fields to change. `stop` permanently ends a study and requires `--yes`; `delete` is limited to unpublished draft studies and also requires `--yes`.

## Research Agent sessions

`research-agent` commands use the configured Expected Parrot API key and operate on sessions the authenticated account can read. They require API-key authentication for the corresponding Coopr session routes.

```bash
edsl research-agent sessions --filter all --page 1 --page-size 50
edsl research-agent sessions --filter all --page 2 --page-size 50
edsl research-agent session <session-uuid>
edsl research-agent session <session-uuid> --section metadata
edsl research-agent session <session-uuid> --section shares
edsl research-agent session <session-uuid> --section files
edsl research-agent files <session-uuid>
edsl research-agent download <session-uuid> --file reports/summary.md --output summary.md
edsl research-agent download <session-uuid> --zip --output session.zip
edsl research-agent pull <session-uuid> --output ./session-copy
```

Session listing returns one page at a time (50 by default, up to 200). Its response includes has_next and next_page so callers can request another page. Use files to list a session's files, download to save one file or a ZIP, and pull to extract the complete session (including chat_history.md) into a new local directory. Pull destinations must not already exist; extracted files and directories are private to your user.

## Conversational surveys

Create a link where an AI interviewer asks a published survey's questions. Share `data.url` with respondents. Anyone with it can use your credits, up to `--limit` (1,000 by default).

```bash
ep humanize conversation create HUMAN_SURVEY_UUID --name "Pilot" --live-calls --limit 500
ep humanize conversation list HUMAN_SURVEY_UUID
ep humanize conversation update HUMAN_SURVEY_UUID --limit 1000
ep humanize conversation pause HUMAN_SURVEY_UUID
ep humanize conversation resume HUMAN_SURVEY_UUID
```

[Conversational surveys](en/latest/humanize_conversations.mdx) lists the supported questions and options.

## Offline fieldwork

Deploy the survey once with Humanize. Use the deployment UUID from the create receipt for both subsequent commands. Share `data.fieldworker_url` with interviewers. Completed interviews appear in the survey’s Responses tab after sync.

```bash
ep humanize create --survey survey.ep --name "Field interviews"
ep humanize field-link HUMAN_SURVEY_UUID
ep humanize responses HUMAN_SURVEY_UUID --output responses.ep
```

For file-based collection, export a compatible Survey as a single HTML file. Import the HTML with fieldworker archives to collect completed interviews into local Results.

```bash
ep surveys export-offline survey.ep -o survey.html
ep surveys import-offline survey.html fieldworker-1.json fieldworker-2.json -o results.ep
ep surveys offline-archive-schema
```

The fieldworker workflow, supported routing, and archive contract are described in [Offline surveys](en/latest/offline_surveys.mdx).

## Results

Use `ep results check-survey pilot.ep web.ep --against approved.ep` to compare archived instruments in one call. The reference can be a Survey, Jobs, or Results file. If any definitions differ, the command returns exit 5 and identifies every comparison by its source path in `error.details`, including files that match. Check the scenario or recorded prompt separately when a question uses templated wording.

```bash
ep results columns results.ep
ep results select results.ep --column "answer.*"
edsl results select --file results.json --column answer.q0 --limit 5
```

To investigate a missing answer, run `ep results outcomes results.ep --question q0 --column scenario.visit`. Omit `--question` to see each question alongside its interview row. Repeat `--column` to include other answers or identifiers. The JSON reports the recorded answer, validation flag, task status, failure stage and code, and known provider-call count. Use `--limit` and `--offset` for additional records. Counts cover the full selection.

Blocked outcomes include failures recorded elsewhere in the same interview. When several tasks failed, this list alone cannot identify the blocking dependency. A null provider-call count means the count is unknown. A skipped task has a saved skip status or a recognized historical EDSL skip marker without conflicting response evidence. A blank with insufficient evidence is unknown. A false validation flag alone is reported as unvalidated because older Results can also record that flag on skipped questions.

Use `ep results exposure pilot.ep --question shade --question lights --column scenario.session` to check which question appeared first in each interview. The report compares recorded presentation start times. It groups simultaneous starts, lists explicit skips and unknown flags separately, and leaves the first question unknown if any selected question lacks presentation evidence or the earliest start is tied. Model answer completion and planned order appear in separately labeled fields when recorded. This command works on previously saved Results by reading their underlying events.

Pass the Results file positionally or with `--file` to `columns`, `select`, `head`, `sample`, `summary`, `review`, `values`, `first`, `cost`, and `export`. For a row preview, `ep results head results.ep --limit 2` returns the first two rows. Both `head` and `sample` accept `--rows` and `--limit`. To save the first two matching rows, use `ep results export results.ep --limit 2 --output preview.csv`. A limit of zero writes just the CSV header or an empty JSON array.

`edsl results columns` and `edsl results select` accept `.ep`, `.json`, and `.json.gz` Results files.

### Query nested answers in memory

Run `python examples/relational_results.py` for a self-contained example with no saved file or model calls. To analyze your own Results, run a read-only SQLite query directly against the package. For example, count how many interviews ranked each option first.

```bash
ep results sql visits.ep --relational --describe
ep results sql visits.ep --relational --query "SELECT question_name, option, COUNT(*) AS first_place FROM rankings WHERE rank = 1 GROUP BY 1, 2 ORDER BY 1, 3 DESC, 2"
```

The description includes `data.tables` with column types, counts and keys, `data.views` with their join fields, and runnable SQL in `data.examples`. Each nested table also has an `example_query` joining it to its immediate parent. Use the same selection for discovery and querying. For example, `--column answer.preference` only loads that answer and its metadata. An additional `--table roster roster.csv` stays flat and can be joined to `interviews`.

In Python, `database_schema()` returns the same dictionary as the CLI's `data`. The query returns an EDSL Dataset.

```python
schema = results.database_schema()
first_choices = results.sql(schema["examples"]["first_choices"], shape="relational")
print(first_choices.to_dicts())
```

Each of those calls builds a fresh in-memory database. Relational queries use `interviews` and retain qualified names such as `"agent.name"`. The default SQL shape still queries `self`.

#### Reuse a snapshot for several queries

Open a session to build the database once. Source edits appear the next time you enter the context. The connection closes at the end of the block and the returned Datasets remain available. Pass `engine="duckdb"` for DuckDB.

```python
with results.database() as db:
    examples = db.schema()["examples"]
    inventory = db.sql(examples["question_inventory"])
    costs = db.sql(examples["inference_costs"])
```

For comparing related surveys, waves or model runs, supply one name per Results object. The names become `result_set_id` values in the database.

```python
from edsl.results import ResultsDatabase

study = ResultsDatabase({"pilot": pilot_results, "main": main_results})
with study as db:
    print(db.sql("SELECT result_set_id, interview_count FROM result_sets").to_dicts())
    print(db.sql(db.schema()["examples"]["question_inventory"]).to_dicts())

study.to_database("study.sqlite")
```

The last line builds a new file from the sources. Use a fresh path each time. The suffix selects the file format independently of the session engine. Each set has its own questions and agents, even when names match. Check question wording and options before pooling answers. To follow people across surveys, join on a shared respondent identifier you collected. Keep separate files when access or retention rules differ.

### Explore Results in a single offline HTML file

Follow [one interview through the explorer](en/latest/guides/results_database.mdx) to see where each answer appears and run the sample queries.

Open the exported file directly in a modern browser. It includes the SQLite database, the sql.js WebAssembly runtime and the interface. It works without a server or internet connection. Try `python examples/results_explorer.py` for a synthetic two-wave travel survey.

```bash
ep results export visits.ep --column 'answer.*' -o visits.html
```

Choose a question in **Survey overview**. For categorical questions, rankings, checkboxes and simple lists, select a bar to filter the response rows. Percentages count distinct interviews against non-null answers to that question version. An interview can select several options. For rankings, the chart counts first choices. Select **View SQL** to inspect the query. For other answer structures, inspect the recorded rows and their related tables.

Select a table or view in the sidebar to query it. Expand **Columns and joins** for field types and links. The **SQL editor** runs one SQLite SELECT or WITH query at a time. Press Ctrl+Enter or Command+Enter to run. Queries see all embedded sets. Sorting, search and CSV download apply to the current preview, capped at 2,000 rows and possibly fewer for wide records. For larger analyses, download the full SQLite snapshot or use the CLI.

```python
results.to_explorer("visits.html", title="Travel survey", columns=["answer.*"])

from edsl.results import ResultsDatabase

study = ResultsDatabase({"pilot": pilot_results, "main": main_results}, columns=["answer.*"])
study.to_explorer("waves.html", title="Survey waves")
```

An open SQLite session can also save its current snapshot with `db.to_explorer("session.html")`. For DuckDB, call `to_explorer` outside the session to build a SQLite snapshot from the sources. Choose a new filename each time. The browser loads the database into memory.

**Anyone with the page can extract the whole embedded database.** Without explicit column selections, it can include prompts, raw replies, exception text and agent details. Review free text and question metadata even in an answers-only export. The interface's search and filters only affect the display.

### Export nested answers to SQLite or DuckDB

[How Results become SQL tables](en/latest/guides/results_database.mdx) explains when an answer gets a column or a child table and how to count two independent lists.

```bash
ep results export visits.ep -o visits.sqlite
ep results export visits.ep --column agent.name --column 'answer.*' -o visits.duckdb
```

In Python, use `results.to_database("visits.sqlite")`. It returns the same table counts that the CLI reports in `data.tables`. Use a new destination each time. SQLite is built in. DuckDB requires the optional `duckdb` Python package in the environment running the export.

The default interview fields are agent, scenario, model, iteration and answer. **Full databases can also contain sensitive prompts, raw provider replies and exception messages.** Use `--column` (Python `columns=[...]`) to restrict fields before sharing. Explicit selections keep the selected fields, their nested data and selected answer metadata. The separate agent, scenario, model and execution tables stay empty. For multiple sets, selectors apply to each source. Filters and limits apply to interviews before expansion. The export builds its tables in memory and uses the shapes observed in those interviews.

Column names resolve against the full input, so requested columns remain available even when a filter or limit returns no rows. A full export keeps source details and task history when every interview is retained. When any interviews are excluded, the export omits unlinked task history because it may describe excluded interviews.

- `interviews` contains one row per Result. Its `_id` is local to the export.
- Each observed list creates a table. For example, `answer.tags` becomes `answer__tags`. Each row has its own `_id`, a `_parent_id` pointing to the immediate parent's `_id`, a zero-based `_index` and the item in `value`. Duplicates keep their positions.
- Dictionaries add dotted columns such as `"value.city"`. A list inside a visit record becomes `answer__visits__tags`. Directly nested arrays use the suffix `__items`. Name collisions get numbered suffixes starting at `_2`.
- The parent keeps structured values as JSON text. An empty list gives `[]` and zero children. A null or missing field gives SQL NULL. Incompatible types in the same column use JSON text for each non-null cell.

For example, count interviews mentioning each mode of transport, even if a person listed it twice.

```sql
SELECT value AS mode, COUNT(DISTINCT _parent_id) AS interviews
FROM answer__tags
GROUP BY value
ORDER BY interviews DESC, mode;
```

To keep a visit with no tags, join its tags with a left join.

```sql
SELECT i."agent.name", v."value.city", v."value.score", t.value AS tag
FROM interviews i
JOIN answer__visits v ON v._parent_id = i._id
LEFT JOIN answer__visits__tags t ON t._parent_id = v._id
ORDER BY i._id, v._index, t._index;
```

Run [the local example](../examples/relational_results.py) with `python examples/relational_results.py visits.sqlite` to create a sample database. It also shows how to count two independent lists without multiplying their rows.

#### Question metadata and SQL views

Use `responses` to look up any selected answer by `interview_id` and `question_id`. An explicit null has a row with SQL NULL in `answer_json`. An absent answer key has no row. The nullable `presented` flag records exposure separately. When the flag is NULL, presentation is unknown.

Join `questions` by `question_id` for the question type, text, options, labels and matrix definitions. Each distinct version among exported answers has its own ID, even if the name is the same. Stored interview metadata takes precedence over the survey. Where available, the recorded menu supplies the option order. The `question_options` table has one row per option with its position and optional label. The presence of an option alone does not establish exposure.

The CLI lists the following views in `data.views`. All include `result_set_id`, `interview_id`, `question_id`, `question_name` and `question_type`. Positions in the views and `question_options` start at one. The generic list tables retain zero-based indexes.

| View | Question types | What each row represents |
| --- | --- | --- |
| `rankings` | Rank | One ranked `option` with `rank` and optional `choice_value` |
| `selections` | Checkbox, checkbox with other, Top K | One selected `option` in saved order |
| `allocations` | Budget, demand, distribution | An `option` and numeric `allocation` in budget units, quantity or probability |
| `matrix_responses` | Matrix, matrix with text, checkbox matrix, side by side | One choice or entry per `item`, with `column_name`, `field_name`, `numeric_value` and `text` where applicable |
| `interview_turns` | Interview, group discussion | One `turn` with `speaker`, newline-joined `text` and available stage, kind, round and private audience metadata |
| `inference_calls` | Any with recorded inference evidence | One interview and question with model, token counts, cost, cache status, attempts and validation status |

#### Agents, scenarios and inference details

In a full database, join `interviews` to `agents`, `scenarios` and `models` by `agent_id`, `scenario_id` and `model_id`. The same keys lead to `agent_traits`, `scenario_fields` and `model_parameters`. Use the model on `inference_calls` to account for a question-specific override.

Join `prompts`, `raw_responses`, `validations` and `inference_usage` on **both** `interview_id` and `question_id`. A failed task may have evidence without an answer. In `exceptions`, entries from task history have a `result_set_id` and `history_index`. Their interview and question IDs are NULL because the history can contain only failed interviews.

For example, compare recorded costs by model while keeping `fresh`, `cached` and `unknown` records separate.

```sql
SELECT result_set_id, model, question_type, cache_status,
       COUNT(*) AS records, COUNT(cost_usd) AS priced,
       AVG(cost_usd) AS mean_recorded_usd
FROM inference_calls
GROUP BY result_set_id, model, question_type, cache_status;
```

Missing prices and token counts are NULL. The view keeps `output_tokens` and `thinking_tokens` separate. When saved counts are absent, provider usage supplies the fallback, with known reasoning tokens subtracted from the completion total. A single record can cover multiple attempts. Recorded prices alone do not establish what was billed.

#### Combining answer views

For example, find how much each person budgeted for their first choice in the travel example.

```sql
SELECT i."agent.name", r.option, a.allocation
FROM rankings r
JOIN allocations a USING (interview_id, option)
JOIN interviews i ON i._id = r.interview_id
WHERE r.question_name = 'preference' AND r.rank = 1
  AND a.question_name = 'spending'
ORDER BY i._id;
```

The views read the exported `response_items` and `transcript_turns` tables. Empty selections produce no item rows. Use `responses.answer_json` to inspect the original structure, including empty arrays and non-text content. Export again to refresh the snapshot after editing Results.

## Live Tests

```bash
EDSL_RUN_LIVE_CLI_TESTS=1 EDSL_LIVE_HUMAN_SURVEY_UUID=<uuid> pytest -q tests/test_cli_live.py
```

Live tests are read-only by default and use an existing human survey. The API does not currently support deleting human surveys through the client, so cleanup is not exposed as a CLI command.

## Rate the items a respondent selected

Given a checkbox named `used`, add a matrix with a row for every selection.

```bash
ep surveys add-question library.ep --question-type matrix --question-name ratings --question-text 'How was each service?' --param 'question_items={{ used.answer }}' --option Poor --option Fair --option Good --option Excellent
```

Use repeated `--question-item` for fixed row labels. If a saved matrix wraps the
checkbox answer in a one-element list, `ep validate --file library.ep` returns
a `NESTED_MATRIX_ROWS` warning. Pass the JSON object from the warning's `patch`
field to `ep surveys update-question library.ep ratings --patch`.

Rehearse two different ratings in a local test interview. The test checks the
decoded answers and requires no provider calls.

```bash
ep jobs build --survey library.ep --output test-job.ep
replies='{"used":["Printing","Story time"],"ratings":{"Printing":"Poor","Story time":"Excellent"}}'
ep jobs test-case test-job.ep --responses "$replies" --expect "$replies"
```

## Pagination

`edsl search`, `edsl jobs list`, and `edsl humanize list` are paginated.

`edsl search` returns pagination metadata from the server when available:

```json
{
  "page": 1,
  "page_size": 10,
  "returned_count": 10,
  "current_page": 1,
  "total_pages": 7,
  "total_count": 63
}
```

`edsl jobs list` always echoes the requested page metadata:

```json
{
  "page": 1,
  "page_size": 10,
  "returned_count": 10
}
```

## Models

`edsl models` uses Expected Parrot's working model catalog and supports capability filters:

```bash
edsl models --service openai
edsl models --search gpt
edsl models --vision
edsl models --no-vision
edsl models --text
edsl models --no-text
```

The response includes `source`, `filters`, `count`, and model capability/pricing fields.

## Inline JSON

Both forms are accepted:

```bash
edsl validate --json '{"type":"free_text","question_text":"Hi"}'
edsl validate --json_data '{"type":"free_text","question_text":"Hi"}'
edsl run --json '{"type":"free_text","question_text":"Hi"}'
edsl run --json_data '{"type":"free_text","question_text":"Hi"}'
```
