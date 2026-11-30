---
name: edsl-scenario-lists
description: Construct EDSL ScenarioLists from Python data, files, combinations, images, or other supported sources.
tags: [edsl, reference]
---

# EDSL ScenarioList

For portable document inputs, run `ep scenarios create --from-file A.pdf --from-file B.pdf --file-key artwork -o proofs.ep`. If a CSV or XLSX already assigns files to records, use `ep scenarios create --from-csv handoff/placements.csv --file-column artwork -o placements.ep`. Add `--id-field placement` to identify every missing reference by record. Run `ep scenarios files placements.ep --id-field placement --limit 0` to verify the embedded bytes by row, field and SHA-256. Each named cell holds a path relative to the table's folder. The saved scenario contains the original file bytes. Reference `{{ scenario.artwork }}` in each question that uses it.

For newline-delimited records such as a downloaded event log, use `ep scenarios create --from-jsonl events.jsonl -o events.ep`. To keep a subset at import, add `--filter "not is_preview"` when the input includes that boolean field. The command reports how many rows it kept and excluded.

Use `ScenarioList` to represent scenario variations for surveys and jobs. Construct from `Scenario` instances, dictionaries, supported CSV/Excel inputs, or combinations. For image scenarios, use `Scenario.from_image(...)` and reference the image field in every question that needs the image.

CSV imports preserve text, including leading zeroes in IDs. To import numeric fields, use the original CSV headers, for example `ep scenarios create --from-csv catalog.csv --column-type price=float --column-type seats=int --output catalog.ep`. Empty numeric cells and invalid numbers produce a validation error with the CSV record number, column and value.

A CSV record with missing or extra fields stops the import before anything is saved. The error reports the record, its source lines, and the expected and actual field counts. Check the layout first with `ep inspect FILE.csv`.

A scenario value must be used in question text where required by EDSL jobs compatibility checks. `ScenarioList` supports normal mutable-sequence operations, including `.append()`. Save durable artifacts with `.git.save(...)`.

See the [detailed construction patterns](references/detailed-guide.md). Related bundles: `edsl:edsl-file-store`, `edsl:edsl-study-files`.

Import a worksheet with `ep scenarios create --from-xlsx stops.xlsx --sheet "Approved stops" --output stops.ep`. Excel text IDs such as `007` and codes such as `NA` stay text. Numeric cells retain their values, including cells with a custom display format.
