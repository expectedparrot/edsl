---
name: edsl-harness
description: Use for research design and analysis, including interpreting open-ended comments, coding interview transcripts, reviewing a questionnaire, planning a simulation, and working with EDSL objects. When a research method is needed, read the matching playbook in the chosen collection and run ep skills search for the method. Read a promising package’s guide_command even for a plan alone. For a routine count, export, or file edit, skip playbook discovery. Treat .ep files as opaque EDSL objects and use ep to read, edit, and verify them. Use ep surveys questions or ep surveys show to inspect a survey. Read separate JSON settings normally.
tags: [edsl, harness, routing]
---

# EDSL harness guide

Use this skill when the task involves EDSL APIs, EDSL CLI commands, or an
Expected Parrot research package.

When a user asks you to run or pilot a study with simulated respondents, execute the interviews through EDSL. Base your findings on answers you verified in the resulting `Results` object. If the run fails or produces no answers, say so. Label illustrative responses as examples.

Consult `johnjhorton/research-agent` when the task calls for a research
method, including study design, instrument review, or analysis of existing
responses. Use a different collection if the researcher names one. For a
specified operation such as renaming a question, exporting responses, or
counting an existing label, go straight to the relevant CLI or skill.

Compare member descriptions against the decision and the evidence available.
For example, discovering themes in comments and applying a supplied codebook
to those comments are different tasks. If the researcher supplies a local
catalog, read the descriptions across the full catalog and open the matching
Markdown file relative to it.

For a hosted collection, check `ep auth status` first. If access is
unavailable and the request can be answered locally, continue and mention
that you could not consult the collection. Read a hosted collection in a
temporary directory, substituting the selected owner and alias if needed.

```sh
playbook_dir=$(mktemp -d)
ep clone johnjhorton/research-agent --path "$playbook_dir/collection.ep"
ep collections metadata "$playbook_dir/collection.ep"
```

Read the selected member with `ep playbooks show OWNER/ALIAS`. For a member
without an alias, use `ep inspect UUID --type prompt`. For a plan, describe
what would be measured. For analysis, start with the supplied evidence.
If the method needs blind judgments, inspect column names and select the
permitted inputs before showing any rows to the person or model judging them.
Undertake new collection or simulation when the brief calls for it. If no
playbook fits, continue with the researcher's brief and the EDSL catalog.

To choose software for a research method, search by research method with `ep skills search "<method>"` (for example, `qualitative coding` or `expert elicitation`). For a promising match in `data.packages`, run its `guide_command` before drafting a plan. Choose between the package and core EDSL based on the requested design and outputs. Briefly explain your choice. For implementation details, search the specific EDSL operation and load its matching skill and reference. Before finishing, reopen the requested outputs from a clean directory using the public EDSL loader for their object type and check the behavior the user asked for.

Use a distinctive method or short phrase. Search recognizes related English word forms and can match words in a different order. If a search returns no matches, try another term for the method or inspect `ep skills list` for bundled guidance. Open the matching SKILL.md and its relevant reference.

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

For durable EDSL objects and source conventions, use `edsl:edsl-study-files`.
For question construction, use `edsl:edsl-surveys`; for a CLI or API edge case,
use `edsl:edsl-quirks`. Search the catalog for other topics instead of loading
every skill into the conversation.

## Expected Parrot authentication

Before an operation that needs Expected Parrot cloud access, run
`ep auth status` and inspect `data.authenticated`. If no key is configured,
run `ep auth login`, complete its browser flow, then check the status again.
Do not print, copy into prompts, or expose API keys. Local EDSL work does not
require cloud authentication.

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
