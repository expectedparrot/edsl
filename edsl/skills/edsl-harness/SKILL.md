---
name: edsl-harness
description: Orientation for EDSL and Expected Parrot tasks, including surveys, simulated respondents, and response analysis. Find version-matched skills, research playbooks, and package guidance, and check cloud access.
tags: [edsl, harness, routing]
---

# EDSL harness

EDSL supports creating surveys, collecting responses from models and people,
and analyzing results. Expected Parrot provides cloud execution and object
sharing. The `ep` CLI exposes these capabilities and their documentation.

## Find guidance

The active installation bundles skills matched to its EDSL version:

```bash
ep skills search "<task topic>" --snippets
ep skills show <skill-name> --reference SKILL.md
ep skills show <skill-name> --reference <relative-path>
```

For common tasks, go directly to the relevant entrypoint:

| Task | Skill |
| --- | --- |
| Create or edit a questionnaire | `edsl-surveys` |
| Ask a model or run a saved job | `edsl-run` |
| Import a respondent CSV | `edsl-agent-lists` |
| Create a human survey link | `edsl-human-survey` |
| Summarize or export saved responses | `edsl-results` |

Load only the relevant entrypoint and the references needed for this task.
Omitting `--reference` retrieves the entire bundle. Search when the task does
not fit a known skill. Responses include
`reference_commands` for linked resources. `ep --help`, `ep <command> --help`,
and `ep info` describe the installed commands and version. Use targeted help
for unresolved syntax and `info` for diagnostics; they are not startup checks.
Once installed guidance provides the needed command, perform the operation
and reopen its output to verify the requested behavior.

For research methods, playbooks, and specialized packages:

```bash
ep search "<research question or method>"
```

Results in `data.results` include descriptions and a `next_command` for more
guidance. `ep search-sources` shows the configured discovery sources.
Research methods and workflows are covered by those task-specific guides.

CLI responses default to JSON: inspect `status`, `data`, and `warnings`;
failures include an `error` with diagnostic information.
Help and explicitly requested raw output such as `--markdown` or `--csv` are
text: check the exit code before consuming them instead of parsing as JSON.

For study design, research discovery, project layout, and existing approval
histories, read [research and project guidance](references/research-and-project-guidance.md).
If a documented command is missing, use `ep info` to compare the active entry
point, interpreter, package directory, and source revision with the expected installation.

## Check Expected Parrot access

Before cloud operations, check credentials and connectivity:

```bash
ep auth status
ep check
```

`auth status` reports whether a key is configured in `data.authenticated`.
`check` verifies access to the configured server; on success,
`data.checks.reachable` and `data.checks.authenticated` are true.
If login is needed, `ep auth login` starts the browser login flow. Recheck
access afterward. Never expose API keys. Local object work does not require
cloud authentication.
