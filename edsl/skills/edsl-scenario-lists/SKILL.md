---
name: edsl-scenario-lists
description: Construct EDSL ScenarioLists from Python data, files, combinations, images, or other supported sources.
tags: [edsl, reference]
---

# EDSL ScenarioList

For newline-delimited records such as a downloaded event log, use `ep scenarios create --from-jsonl events.jsonl -o events.ep`. To keep a subset at import, add `--filter "not is_preview"` when the input includes that boolean field. The command reports how many rows it kept and excluded.

Use `ScenarioList` to represent scenario variations for surveys and jobs. Construct from `Scenario` instances, dictionaries, supported CSV/Excel inputs, or combinations. For image scenarios, use `Scenario.from_image(...)` and reference the image field in every question that needs the image.

A scenario value must be used in question text where required by EDSL jobs compatibility checks. `ScenarioList` supports normal mutable-sequence operations, including `.append()`. Save durable artifacts with `.git.save(...)`.

See the [detailed construction patterns](references/detailed-guide.md). Related bundles: `edsl:edsl-file-store`, `edsl:edsl-study-files`.

Import a worksheet with `ep scenarios create --from-xlsx stops.xlsx --sheet "Approved stops" --output stops.ep`. Excel text IDs such as `007` and codes such as `NA` stay text. Numeric cells retain their values, including cells with a custom display format.
