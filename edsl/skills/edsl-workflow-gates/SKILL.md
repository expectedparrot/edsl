---
name: edsl-workflow-gates
description: Define and verify evidence-backed gates for agent-managed research tasks with the `ep workflow` CLI. Use when a task needs an auditable definition of done, user approval, file checks, or command verification.
tags: [edsl, cli, workflow-gates, provenance]
---

# Project sign-offs

`ep workflow` records ordered gates in `.ep-workflow/`. Freeze the gate definitions before attesting user approvals or verifying automatic file and command gates. Clearing an earlier gate invalidates downstream passes.

`ep workflow audit-files --root . --csv review.csv` compares current files with active file receipts without rerunning command gates. Read `data.files` on success or `error.details` on mismatch (exit 5). Both include the gate, path, finding and hashes.

[Setup, attestation and verification](references/examples.md). Respondent workflows use `edsl:edsl-orchestration`.
