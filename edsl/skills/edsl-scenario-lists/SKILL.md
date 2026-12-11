---
name: edsl-scenario-lists
description: Construct EDSL ScenarioLists from Python data, files, combinations, images, or other supported sources.
tags: [edsl, reference]
---

# Stimulus rows

Pipe each needed field into the question, e.g. `{{ scenario.artwork }}`. Use `edsl:edsl-agent-lists` for respondent traits.

```bash
ep scenarios create --from-csv catalog.csv --column-type price=float -o catalog.ep
ep scenarios create --from-xlsx stops.xlsx --sheet "Approved stops" -o stops.ep
ep scenarios create --from-jsonl events.jsonl --filter "not is_preview" -o events.ep
ep scenarios edit-item stops.ep --index 0 --patch '{"city":"Boston"}' -o revised.ep
```

CSV fields default to text, including leading zeros. Numeric conversions reject blanks and invalid values. Record-width errors identify the source lines. Excel imports preserve cell values, including text IDs and numeric cells with display formatting.

| Operation | Command |
| --- | --- |
| All combinations | `ep scenarios cross sites.ep messages.ep slots.ep -o design.ep` |
| Keyed lookup | `ep scenarios join visits.ep rates.ep --on site --id-field visit_id -o priced.ep` |
| Wide to long | `ep scenarios unpivot counts.xlsx --sheet Counts --id site --value jan --value feb --name-column month --value-column visits -o long.ep` |
| Long to wide | `ep scenarios pivot long.ep --id site --name-column month --value-column visits -o wide.ep` |
| Validate every row | `ep scenarios check-rows data.ep --require bounds "0 <= low <= high <= eligible" --id-field id --limit 0` |
| Release selected fields without prior history or codebook | `ep scenarios transform source.ep --select participant_code --select score --fresh-package -o partner.ep` |

Use `--check-only` to preview product size, audit lookup matches, or detect duplicate pivot cells. For join audits, add `--require-value FIELD` and `--id-field ID` to distinguish unmatched records from matched rows with missing values. For conditional checks use `--require-if NAME WHEN EXPRESSION`. `ep scenarios show` previews a page. `ep scenarios export frame.ep -o rows.ndjson` exports every row. Reimport a JSON array with `--from-json`.

For portable attachments, import with `--from-file` or `--file-column` and verify with `ep scenarios files`. See `edsl:edsl-file-store` and [construction patterns](references/detailed-guide.md).
