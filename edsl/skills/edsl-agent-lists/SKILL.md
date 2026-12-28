---
name: edsl-agent-lists
description: Import a respondent CSV, build AgentLists, create matched persona variants, draw random samples without replacement from a roster, and check recruitment quotas across traits.
tags: [edsl, reference]
---

# Respondent panels

```bash
ep agents create --from-csv people.csv --name-field respondent_id --require-unique-names --output panel.ep
ep inspect panel.ep --sample 5
```

`Agent.name` is separate from traits. For printed Excel badges such as 007, use `--from-xlsx`, `--sheet` and `--excel-name-padding`. Use `--check-only` instead of an output path to locate blank or duplicate IDs, including their Excel rows.

Pass shared respondent directions with `--instructions`. Inspect `respondent_instructions.custom_count` in the receipt and each sampled agent’s codebook and `traits_presentation_template`. Even with a partial sample, `panel_variation.varying_fields` covers the full roster.

```bash
ep agents edit-item panel.ep --name 007 --patch '{"traits":{"shift":"night"}}' -o revised.ep
ep agents variants panel.ep --name 007 --variant '{"name":"007-night","traits":{"shift":"night"}}' -o matched.ep
ep agents check-quotas panel.ep --quotas quotas.csv --by region --by shift --output exceptions.csv
ep agents sample-quotas panel.ep --quotas quotas.csv --seed pilot -o pilot.ep
```

Variants inherit instructions and unchanged traits. Select by index for duplicate or unnamed respondents. Quota checks count joint cells and give unlisted cells a target of zero. Seeded sampling without replacement depends on roster order. For invitation addresses use `ep agents check-contacts` with `--unique-email` or `--summary-only`.

[Python construction, traits and instructions](references/construction.md)
