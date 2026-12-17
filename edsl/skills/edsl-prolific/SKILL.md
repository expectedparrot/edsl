---
name: edsl-prolific
description: EDSL API and CLI integration for associating Prolific studies with humanized surveys.
tags: [edsl, humanize, integration]
---

# Prolific fielding

Use `ep humanize prolific` with a deployed human survey UUID. Creating a draft, checking it with read-only `preflight`, and publishing it are separate operations. The preflight default estimates recruitment credits. Pass `--required-credits` to include separately estimated interview runtime.

[Filters, cost, study configuration, publication and response export](references/api-and-cli.md)
