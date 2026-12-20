---
name: edsl-dossier
description: Build and maintain EDSL Dossiers, versioned records of sourced, evidence-backed facts about companies, people or other entities, with the `ep dossier` CLI or `edsl.Dossier`.
tags: [edsl, dossier, evidence, research]
---

# Dossiers

A Dossier stores typed claims about entities. Every claim cites evidence (source, verbatim excerpt, retrieval date) and has a `valid_from` date. Claims are never edited. `supersede`, `retract` and `end` add corrections, so history stays queryable. The dossier is a directory of immutable transactions. `pack` saves it as a new version of one `.ep` file.

```bash
ep dossier init acme --name "AI interviewer market"
export EP_DOSSIER=acme
ep dossier kind Company
ep dossier entity Company Acme --idempotency-key company-acme
ep dossier question employees --for Company --type Int --label Employees
ep dossier record --subject Acme --question employees --value 12 --valid-from 2026-01-01 \
  --source-title "Acme profile" --source-type web --url https://example.com/acme \
  --retrieved-at 2026-01-02 --excerpt "Acme has 12 employees." \
  --idempotency-key acme-employees-2026-01-02
ep dossier records --kind Company
ep dossier doctor
ep dossier pack acme.ep -m "First pass"
```

Rules:

- Design the schema before collecting at scale. Give stable things their own kinds. Model repeated events (funding rounds, jobs, appointments) as entities. Use `Ref[Kind]` for relationships, never a name in a String field. Prefer typed atomic fields (Int, Year, Date, Enum, Bool, Quantity, URL) over prose. Pilot a few typical, missing and changing cases first.
- Never invent evidence. `--excerpt` must quote the source verbatim. `--source-type` is web, report, interview, personal, model or other. Set `--retrieved-at` to when the source was read and `--valid-from` to when the fact became true.
- A failed search is not a negative answer. Use `record_not_found` instead of recording `false` or `0`.
- Use a stable `--idempotency-key` on automated writes, so a retry writes nothing new.
- When a value changes over time (a new job, a new headcount), `end CLAIM_ID --valid-to DATE` the old claim and `record` the new one from that date. Use `supersede CLAIM_ID` only to correct a claim that was wrong, and `retract CLAIM_ID` to withdraw one. Two claims valid at the same time show as a list in `records` and as an entry in `conflicts`.
- Never edit files under `ledger/` or `.dossier/` directly. Run `ep dossier doctor` after a batch of writes.

`records` and EDSL exports show what is true now. `--valid-at DATE` shows what was true then, `--known-at DATE` shows only what had been recorded by then (for audits), and `--any-time` ignores claim dates. Commands read `--path`, then `EP_DOSSIER`, then the current directory. `ep dossier log acme.ep` lists versions; `ep dossier unpack acme.ep DIR --ref HEAD~1` restores an older one. `ep dossier export --format agent-list --kind Company --output agents.ep` gives an AgentList of the values true now (`scenario-list`, `matrix-csv`, `claims-jsonl` also work). `ep dossier export --format html --output acme.html` writes a self-contained explorer: one table per kind, and clicking a value shows its claims and quoted evidence. Pushing dossiers to Expected Parrot is not supported yet.

See [Detailed guide](references/detailed-guide.md) for field types, corrections, the Python API, versions and Epiq import. See `edsl:edsl-agent-lists` for working with exported AgentLists.
