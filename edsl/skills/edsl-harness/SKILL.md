---
name: edsl-harness
description: Use for research design and analysis, including interpreting open-ended comments, coding interview transcripts, reviewing a questionnaire, planning a simulation, and working with EDSL objects. When a research method is needed, run ep search for the decision. Follow the relevant next_command to read a playbook or package guide even for a plan alone. For a simple descriptive report, count, export, or file edit, skip playbook discovery. Treat .ep files as opaque EDSL objects and use ep to read, edit, and verify them. Use ep surveys questions or ep surveys show to inspect a survey. Read separate JSON settings normally.
tags: [edsl, harness, routing]
---

# EDSL harness guide

If a documented command is missing, run `ep info` in the same environment and check the installation paths and source revision. Use the group's `--help` to see the available commands.

Use this skill when the task involves EDSL APIs, EDSL CLI commands, or an
Expected Parrot research package.

When a user asks you to run or pilot a study with simulated respondents, execute the interviews through EDSL. Base your findings on answers you verified in the resulting `Results` object. If the run fails or produces no answers, say so. Label illustrative responses as examples.

Match the method to the requested deliverable. For a simple descriptive report,
counts, a brief summary of a small set of responses, an export, or a question
rename, go directly to the relevant CLI or skill. Do not turn these tasks into
a qualitative-coding study or add a model panel unless the user asks for it or
the analysis requires it. A discovery suggestion does not expand the task.

For counts of human respondents who logged a particular browser event, use
`ep results event-summary --help` with the saved Results and full event downloads.
For a custom report joining saved Results to other Results, CSVs, or JSON Lines event
logs, use `ep results sql --help`. It can run a saved query and write the full
report from the original files.

When study design, instrument review, or substantive analysis needs a research
method, start with `ep search "<decision or method>"`. Search before previewing
rows if the chosen method requires blind judgments.

Read the descriptions in `data.results` and follow the relevant `next_command`.
A playbook can guide the design and a package can implement it. If both
contribute to the decision, read both.
Read a promising guide before recommending the approach, even for a plan alone.
Open the material needed for the requested deliverable. Distinguish a plan
from an executed study and base analysis on the evidence the researcher supplied.

Search uses the researcher's configured sources (`ep search-sources`). If
they name a hosted collection for this task, pass `--collection OWNER/ALIAS`
for this search. If they supply a local catalog, read its descriptions and
open the selected Markdown file relative to it. When remote discovery is
unavailable, inspect the warnings and use the available local guidance.
For implementation details, use `ep skills search "<operation>" --snippets`.
Validate requested EDSL artifacts by reopening them and checking the requested behavior.

For local edits to existing .ep files, start with the object's CLI commands (for surveys, `ep surveys --help`). Use their local edit and verification commands, and inspect the help for any companion browser settings.

## Ask the researcher

Ask when the answer would change the work. For example, if someone asks for
help understanding why customers leave, ask whether they want a survey draft
or help running the study from pilot through analysis. If they already asked
for a specific edit, make it. Use a tool exposed in the current session for
asking the user a question. Its name varies by harness. If no such tool is
available in the current mode, ask in chat. Group questions the user can
answer together. When one answer
determines the next question, ask them in sequence. Wait for the answers
before making decisions that depend on them.

If the host advertises EDSL user-input cards, build a small local `.ep` Survey
with native `ep surveys` commands and run `ep ask brief.ep --output brief.answers.json`.
This asks the person in the current conversation, not simulated respondents.
The command returns `data.state: awaiting_user`; stop dependent work until the
host resumes the conversation with the saved response. Never supply answers on
the user's behalf. Inspect the response's `status`, `answers` keyed by question
name, and `skipped` names. Cancellation and skipping are not consent or answers.
The receipt includes the frozen EDSL Survey and its SHA-256. It is JSON, not an
EDSL Results object. Keep this clarification survey separate from the study's
participant questionnaire.

The initial cards support static free-text, multiple-choice and checkbox
questions with string options. They reject custom routing, memory, templating,
randomization, sampling, shared-state steps and probabilistic responses.
Without a connected host, `ep ask` returns
`USER_INPUT_UNAVAILABLE`; ask in ordinary chat or use an available host tool.

For a more involved brief, offer a tailored web questionnaire the researcher
can complete on their own time. For example, ask whom they want to hear from,
then show recruitment questions only if they choose human participants. If
they choose the form, use `edsl:edsl-human-survey` to build and host it with
`ep humanize create --survey brief.ep`. Give the researcher the respondent
URL and keep the returned survey UUID. Once they finish, retrieve their
answers with `ep humanize responses UUID --output brief-answers.ep`, read
the completed response, and use it to continue the study. Keep those design
decisions separate from the participant responses the study will collect.

## Find the right EDSL guidance

Use the installed `ep` CLI. For a simple survey, start with
`ep skills show edsl-surveys --reference SKILL.md`. When the right skill is
unclear, use `ep skills search "<task topic>" --snippets` and retrieve the
matching skill's `SKILL.md`. Read additional references by relative path
when the task calls for them. Parse the JSON status, data, and warnings.

Do not locate skill files by resolving `edsl.__file__` or constructing paths
under `site-packages`. Those paths are package internals and can bypass the
catalog for the active `ep` environment. The CLI returns the skills bundled
with that installed EDSL version. If a relevant skill is missing, check the
installed version and use that version's CLI help and documentation rather
than guessing command flags.

For a saved questionnaire audit, `ep surveys audit SURVEY` returns the full instrument and an offline reviewer brief. Load `edsl-surveys` for the finding format, selecting edits, and bulk updates.

A project with `.ep-workflow/` has a saved approval history. Use `ep workflow status` to inspect sign-offs and `ep workflow audit-files` to compare the present files with the active receipts. Add `--csv review.csv` for a handoff. The audit returns all file findings, including on a mismatch, without rerunning the study.

For durable EDSL objects and source conventions, use `edsl:edsl-study-files`.
For question construction, use `edsl:edsl-surveys`; for a CLI or API edge case,
use `edsl:edsl-quirks`. Search the catalog for other topics instead of loading
every skill into the conversation.

## Expected Parrot cloud access

Before an operation that needs Expected Parrot cloud access, run
`ep auth status`. Its `data.authenticated` can mean only that a key is
configured; it is not proof that the server accepted the key or is reachable.
If no key is configured, run `ep auth login` when network access is available,
complete its browser flow, then check again. A key supplied through the
environment does not require a local `.env` file.
Do not print, copy into prompts, or expose API keys. Local EDSL work does not
require cloud authentication.

When a cloud command fails, distinguish connection failures from credential
rejection before suggesting a fix. Use `ep check --timeout 10` in the same
execution environment; inspect its reported configuration source and
`checks.reachable` and `checks.authenticated` (in `error.details` on failure).
Confirm the check uses the same configuration as the failed command.

- For DNS, connection, or timeout errors, inspect the agent session's network
  and sandbox permissions first. If network access is disabled, say so and
  explicitly suggest enabling network access for the session. Use a permitted
  network approval mechanism when available; otherwise explain the setting
  the user needs to change. Do not bypass restrictions. If access is enabled,
  investigate the configured host, DNS, proxy, or service availability.
- For an explicit credential rejection from the server, investigate the key
  or login. A connection failure alone is not evidence of an invalid key;
  replacing it or adding `.env` will not restore blocked network access.
- A successful browser or HTTP-tool request does not establish that the
  process running `ep` has the same network access.

After access is restored, retry the original CLI operation. For a create or
submit request whose outcome is uncertain, check remote state first to avoid
duplicates. While access remains blocked, finish useful local work and state
what has and has not been published or run.

## Organize new EDSL work

First inspect the current project and follow its existing structure. Do not
move or replace existing files just to match a template. For a new, small EDSL
study, keep object construction in separate readable files, for example:

```text
study/
  study_survey.py
  study_agent_list.py       # when the study needs agents
  study_scenario_list.py    # when the study needs scenarios
  study_model_list.py       # when a reusable model panel is useful
  results/
  analysis/
  writeup/
```

Use only the components the study needs. Keep model execution out of module
import side effects, validate inputs before running, and save durable objects
in supported `.ep` packages. Load `edsl:edsl-study-files` for the exact source
and CLI conventions.

## Find an Expected Parrot package

The directory includes tools such as Green for conjoint studies and Roth for stable matching. Search by the method even if the researcher does not know a project name. Use the package guide to identify required inputs and decisions. After installation, run its `installed_guide_command`. In a study workspace, use `installed_next_command` when present and follow the package’s recommendation. If your CLI version predates package search, check the [Expected Parrot package directory](https://github.com/expectedparrot/directory).

Follow package-specific guidance alongside the relevant `edsl:` skills. Keep
EDSL object construction and execution aligned with the installed EDSL version.
