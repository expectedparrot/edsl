---
name: edsl-file-store
description: Use EDSL FileStore and FileStoreList objects for files in scenarios and survey answers.
tags: [edsl, reference]
---

# Attach files to a question

```bash
ep scenarios create --from-file A.pdf --from-file B.pdf --file-key artwork -o proofs.ep
ep scenarios create --from-csv handoff/placements.csv --file-column artwork --id-field placement -o placements.ep
ep scenarios files placements.ep --id-field placement --limit 0
```

A file-column path is relative to its source table. The package embeds the bytes. Reference `{{ scenario.artwork }}` in **each question** needing the attachment. For a field selected by name use `{{ scenario[scenario.pick] }}`.

To attach prior uploads use `{{ upload.answer }}` for the list or `{{ upload.answer[1] }}` for the second file. Only rendered references attach files. Repeated references reuse the first attachment.

```bash
ep jobs preview-prompt packet.ep review --interview-index 0 --expect-files 1
ep jobs preview-prompt packet.ep review --answer-file upload first.txt --answer-file upload second.txt --expect-file-sha256 HEX
```

Repeat digest expectations in attachment order to check a conditional branch. For Python construction and upload conversion see the [FileStore guide](references/detailed-guide.md).
