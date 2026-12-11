---
name: edsl-human-survey-preview
description: Render an EDSL humanized survey locally with the optional Runway preview tool.
tags: [edsl, reference]
---

# Local browser preview

For a local screen-by-screen rehearsal through completion, run `ep surveys check-paths survey.ep --schema web.json --routes routes.json --page-csv screens.csv`. Each named answer set produces its own sequence of visible pages.

The optional `runway` tool renders a saved survey and Humanize schema, including groups, scenarios, images and CSS. Use it to check static layout. Server-side behavior requires a deployed survey.

[Preview commands, inputs and coverage](references/detailed-guide.md)
