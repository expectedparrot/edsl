---
name: edsl-human-survey-paper
description: Create printable EDSL paper surveys, feedback cards, comment cards, fillable PDF exams and bubble sheets. Choose paper question types, range brackets, X scales, graph paper and character boxes. Print packets, collect QR photo uploads or bulk scans, review handwriting and continue online in Humanize using the ep CLI or Python API.
tags: [edsl, humanize, paper, pdf, scans]
---

# Paper surveys in EDSL and Coopr

Choose the operation the user needs. A request to see a card or try a layout only needs a local proof. If a user already has a live form or scans, start with its existing identifiers.

| Goal | Starting point |
| --- | --- |
| Choose a question type and a scannable way to answer | [Decision table and meeting window example](references/questions.md) |
| Design a feedback card, print a questionnaire or test a BubbleSheet exam | [Layout, Humanize schema and test copies](references/design.md) |
| Register a QR code, print copies, collect a stack, review or get Results | [Registration, uploads and review](references/collection.md) |
| Finish on a phone or add an AI interviewer | [Paper-to-online continuation](references/design.md#continue-online) |
| Use the paper survey API from Python | [Survey and Coop API](references/python.md) |
| Print a quiz or one version per scenario and read scans locally, without Coop | `edsl:edsl-paper-scans` |

For an existing survey, use the `paper` extra to make a local proof. Choose settings from the brief. Ask only about decisions that change the study or what happens to respondent data.

```bash
ep surveys export-pdf survey.ep --title "Session feedback" -o proof.pdf
```

Read the JSON `status`, `warnings` and `data.online`. Inspect the rendered PDF for readable type, answer space, skip instructions, corner marks and the intended submission wording. Explain any questions that move online. A proof has an inactive code. For a live collection, give the organizer the **registered PDF** from `ep humanize paper create`. Creating a survey or saving a schema alone does not register a form.

Infer `survey.paper.print_defaults.collection_mode` from how the organizer plans to collect the paper. Use `proctor` for hand-in, `self_upload` for phone submission and `either` when both are offered. If the same sheet might arrive twice, register one numbered packet per person. Use `collection_instructions` for specific directions such as a return location. See [collection settings](references/design.md#collection-mode).

Enabling handwriting drafts adds a disclosure. Phone and default organizer uploads spend no transcription credits. Use `upload --transcribe` or `transcribe --all` only for an explicitly requested paid upload. Keep drafts pending for human review.

Use one packet per person for multi-page forms and online continuations. Preserve the survey UUID, form UUID and original file for each run. Check outstanding runs before changing the deployed survey or schema. Even a styling edit can invalidate printed codes. Keep originals, scans and private continuation links out of public examples.

For questionnaire authoring see `edsl:edsl-surveys`. For web deployment and interview settings see `edsl:edsl-human-survey`. For analysis of completed responses see `edsl:edsl-results`.
