---
name: edsl-scenario-lists
description: Construct EDSL ScenarioLists from Python data, files, combinations, images, or other supported sources.
tags: [edsl, reference]
---

# EDSL ScenarioList

For a factorial design with every combination of rows from two or more saved lists, run `ep scenarios cross sites.ep messages.ep slots.ep -o design.ep`. Use `--check-only` to see the product size first. Reuse the command when an input changes. For a lookup with matching keys, use `ep scenarios join` instead.

For a custom sampling or analysis script, export every record with `ep scenarios export frame.ep -o rows.json`. For a partner that accepts one JSON object per line, use `-o rows.ndjson`. The receipt gives the exported count. Use `ep scenarios show` to preview a page. Work with the JSON array, then write the selected records through `ep scenarios create --from-json selected.json -o selected.ep`. Reopen the output with `ep validate --file selected.ep --type scenario_list`. In Python, use `ScenarioList.git.load(path, sync_coop=False)` and `ScenarioList(rows).git.save(output_path, sync_coop=False)` when the script needs native EDSL types.

To revise one item in a saved list, run `ep scenarios edit-item scenarios.ep --index 0 --patch '{"city":"Boston"}'`. Use `--insert` to append or insert an item and `--remove --index N` to delete one. Add `--output revised.ep` to keep the original.

To verify a saved dataset against arithmetic or eligibility rules, run `ep scenarios check-rows data.ep --require bounds "0 <= low <= high <= eligible"`. Repeat `--require NAME EXPRESSION` for each independent check. When a rule applies only to some records, use `--require-if NAME WHEN EXPRESSION`, for example `--require-if stock "active" "units > 0"`. The report counts skipped rows for each rule. Add `--id-field` when a reviewer needs record identifiers. The CLI checks every row. For a complete audit file, pass `--limit 0`. Otherwise the report lists up to 20 failed rows and sets `truncated` when there are more.

For wide-to-long repeated measurements, run `ep scenarios unpivot wide.ep --id person --value before --value after --name-column visit --value-column score -o long.ep`. For one row per person, use `ep scenarios pivot long.ep --id person --name-column visit --value-column score -o wide.ep`. Repeat `--id` for composite keys. Use `--check-only` in place of the pivot output to find a duplicate cell with its source rows and values.

For an analyst handoff, select the fields to release with `ep scenarios transform source.ep --select participant_code --select score --fresh-package -o partner.ep`. This writes the selected rows with their original types into a single-revision file, excluding the codebook and earlier drafts. Inspect the rows and run `ep log partner.ep` before sharing.

For portable document inputs, run `ep scenarios create --from-file A.pdf --from-file B.pdf --file-key artwork -o proofs.ep`. If a CSV or XLSX already assigns files to records, use `ep scenarios create --from-csv handoff/placements.csv --file-column artwork -o placements.ep`. Add `--id-field placement` to identify every missing reference by record. Run `ep scenarios files placements.ep --id-field placement --limit 0` to verify the embedded bytes by row, field and SHA-256. Each named cell holds a path relative to the table's folder. The saved scenario contains the original file bytes. Reference `{{ scenario.artwork }}` in each question that uses it.

For newline-delimited records such as a downloaded event log, use `ep scenarios create --from-jsonl events.jsonl -o events.ep`. To keep a subset at import, add `--filter "not is_preview"` when the input includes that boolean field. The command reports how many rows it kept and excluded.

Use `ScenarioList` to represent scenario variations for surveys and jobs. Construct from `Scenario` instances, dictionaries, supported CSV/Excel inputs, or combinations. For image scenarios, use `Scenario.from_image(...)` and reference the image field in every question that needs the image.

CSV imports preserve text, including leading zeroes in IDs. To import numeric fields, use the original CSV headers, for example `ep scenarios create --from-csv catalog.csv --column-type price=float --column-type seats=int --output catalog.ep`. Empty numeric cells and invalid numbers produce a validation error with the CSV record number, column and value.

A CSV record with missing or extra fields stops the import before anything is saved. The error reports the record, its source lines, and the expected and actual field counts. Check the layout first with `ep inspect FILE.csv`.

Use scenario rows for the situations respondents evaluate. Pipe each detail needed for a decision into the corresponding question; other columns can serve as identifiers or analysis metadata. When a row describes the simulated respondent making the decision, import it as an `AgentList` (see `edsl:edsl-agent-lists`). `ScenarioList` supports normal mutable-sequence operations, including `.append()`. Save durable artifacts with `.git.save(...)`.

See the [detailed construction patterns](references/detailed-guide.md). Related bundles: `edsl:edsl-file-store`, `edsl:edsl-study-files`.

Import a worksheet with `ep scenarios create --from-xlsx stops.xlsx --sheet "Approved stops" --output stops.ep`. Excel text IDs such as `007` and codes such as `NA` stay text. Numeric cells retain their values, including cells with a custom display format. For repeated measurement columns in Excel, turn the worksheet into rows directly with `ep scenarios unpivot counts.xlsx --sheet Counts --id site --value jan --value feb --name-column month --value-column visits -o visits.ep`. Repeat `--id` for each identifier to keep. Use exact worksheet headers.
