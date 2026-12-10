---
name: edsl-agent-lists
description: Build and import AgentLists, create matched persona variants, draw random samples without replacement from a roster, and check recruitment quotas across traits.
tags: [edsl, reference]
---

# EDSL AgentList

For a basic CSV import, use the column that identifies each person as the name:

```bash
ep agents create --from-csv people.csv --name-field respondent_id --output people.ep
ep inspect people.ep --sample 5
```

Check the saved count, names (including leading zeros), and traits against the
source. The name field is separate from traits. Use an appropriate sample size
for the task; a small roster can be checked in full. This is local work and needs
no model, job, or cloud discovery. Use `ep agents create --help` for other inputs
or import controls.

To revise one item in a saved list, run `ep agents edit-item agents.ep --index 0 --patch '{"traits":{"city":"Boston"}}'`. Use `--insert` to append or insert an item and `--remove --index N` to delete one. Add `--output revised.ep` to keep the original.

For matched personas, use `ep agents variants panel.ep --name 007 --variant '{"name":"007-night","traits":{"shift":"night"}}' -o study.ep`. Repeat `--variant` in one command to append several copies of that same respondent. Each keeps all other stored traits, instructions, codebook, categories and presentation template. Use `--index` for unnamed respondents or duplicate names.

Use `AgentList` to represent respondent personas or other agents in EDSL. Construct from `Agent` instances or use `ep agents create` for CSV and Excel inputs. Pass shared interview directions with `--instructions`, using inline text or a UTF-8 file. For a panel with a requested speaking style, check `respondent_instructions.custom_count` in the creation receipt. Each person’s traits can describe their circumstances. See the [construction guide](references/construction.md).

`name` is reserved by `Agent`: pass it as `Agent(name=..., traits={...})`, not inside `traits`. For tabular data, use the `--name-field` option when a column supplies names. Save durable objects with `agent_list.git.save('agents.ep')` and load with `AgentList.git.load(...)`. When each name identifies one respondent, add `--require-unique-names` to the import. A validation error lists blank names and repeated IDs by one-based data record and leaves the output untouched. To audit a roster before release, use `--check-only` in place of `--output`; the same import and identity checks run in memory. For Excel, choose the worksheet with `--sheet`. Use `blank_excel_rows` and each duplicate’s `excel_rows` to locate cells in the workbook.

When agent names must match **printed Excel badges**, add `--excel-name-padding`
and use the exact source header for `--name-field`. Integer badge cells with
formats `000` or `00` become text with the indicated width. Literal text IDs
are copied as stored. Use `--require-unique-names` to check those final names
before saving. Other trait columns retain their normal types.

To check respondent instructions and trait definitions in a saved panel, run `ep inspect panel.ep --sample 5`. Each sampled agent shows the effective instruction, its source, the codebook, and `traits_presentation_template`. This template determines how traits appear to the simulated respondent. Two panels with identical trait values can present different information. With a partial sample, `panel_variation.varying_fields` reports differences across the entire panel. Use the returned `inspect_all` arguments when you need the remaining records.

Compare a saved panel with its recruitment CSV using `ep agents check-quotas panel.ep --quotas quotas.csv --by region --by shift`. The check counts joint combinations and gives unlisted cells a target of zero. Add `--output exceptions.csv` for a handoff. A `QUOTA_MISMATCH` means the audit completed and the panel needs attention.

For a stratified pilot drawn from an existing roster, use `ep agents sample-quotas roster.ep --quotas quotas.csv --seed pilot -o pilot.ep`. Reuse the seed and ordered roster to repeat the draw. If the command reports shortages, use the per-cell available counts to discuss recruitment or revised targets.

Use `ep agents create --help` and `ep agents transform --help` for the installed CLI options. Related EDSL bundles: `edsl:edsl-scenario-lists`, `edsl:edsl-study-files`.

To check a saved respondent list for missing or shared invitation addresses, use `ep agents check-contacts --help`. It also accepts Jobs containing a roster. For an aggregate handoff, add `--summary-only`. Use `--unique-email` if each respondent needs a different inbox.
