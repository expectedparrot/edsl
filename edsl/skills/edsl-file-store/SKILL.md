---
name: edsl-file-store
description: Use EDSL FileStore and FileStoreList objects for files in scenarios and survey answers.
tags: [edsl, reference]
---

# EDSL FileStore

For portable document inputs, run `ep scenarios create --from-file A.pdf --from-file B.pdf --file-key artwork -o proofs.ep`. If a CSV or XLSX already assigns files to records, use `ep scenarios create --from-csv handoff/placements.csv --file-column artwork -o placements.ep`. Add `--id-field placement` to identify every missing reference by record. Run `ep scenarios files placements.ep --id-field placement --limit 0` to verify the embedded bytes by row, field and SHA-256. Each named cell holds a path relative to the table's folder. The saved scenario contains the original file bytes. Reference `{{ scenario.artwork }}` in each question that uses it.

`FileStore(path=...)` wraps a local image, document, data file, or other supported file for use as an EDSL value. Place it in a `Scenario`, then reference the scenario field in question text, for example `{{ scenario.file_path }}`. EDSL resolves the stored content when constructing the model input.

`FileStore` also provides helpers such as `extract_text()`, `mime_type`, `is_image()`, and `to_scenario_list()` for supported formats. File upload answers can be converted with `FileStore.from_file_upload_answer`; generated image answers can be passed to later image-generation questions. See the [detailed FileStore guide](references/detailed-guide.md).

Related bundles: `edsl:edsl-scenario-lists`, `edsl:edsl-surveys`.
