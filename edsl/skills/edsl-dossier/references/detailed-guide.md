# Dossier detailed guide

## Contents

- [Concepts](#concepts)
- [Field types](#field-types)
- [Recording claims](#recording-claims)
- [Corrections](#corrections)
- [Reading](#reading)
- [Versions and the .ep file](#versions-and-the-ep-file)
- [Python API](#python-api)
- [Epiq projects](#epiq-projects)

## Concepts

| Term | Meaning |
|---|---|
| Kind | A type of entity, such as `Company`, `Person` or `FundingRound`. |
| Entity | One thing of a kind, with a stable `entity_id`. |
| Question | A typed field for one kind, such as `employees` (Int) for `Company`. |
| Evidence | A captured source: title, type, URL, retrieval date and a verbatim excerpt. |
| Claim | A value for one entity and question, citing evidence, true from `valid_from`. |

Each write is one immutable transaction with an ID, actor, timestamp and SHA-256 digest. The SQLite projection under `.dossier/` is disposable and is rebuilt from the transactions when it is missing or stale.

## Field types

`--type` takes `String`, `URL`, `Image`, `Date`, `DateTime`, `Year`, `Interval[Date]`, `Int`, `Float`, `Probability`, `Bool`, `Json`, `Enum[a,b,c]`, `Quantity[unit]`, `Distribution[Float]`, `Distribution[Enum[a,b]]` or `Ref[Kind]`. Values are validated on write. `--cardinality many` allows a list, such as several founders:

```bash
ep dossier kind Person
ep dossier question founders --for Company --type "Ref[Person]" --cardinality many
```

A `Ref[Kind]` value is a list of entity IDs. In `records` and EDSL exports it shows the referenced names.

## Recording claims

`record` captures the evidence and asserts the claim in one transaction. `--source-type` is one of web, report, interview, personal, model or other. `--value` is parsed as JSON when it is valid JSON (`12`, `true`, `["ent_…"]`), otherwise it is kept as text. `--subject` and `--question` take names or IDs; pass `--kind` if a name is used by more than one kind. `--confidence` is `low`, `medium` (default) or `high`.

Several claims can cite one source. In Python, capture it once with `capture_evidence(...)` and pass its `evidence_id` to `assert_claim(subject_id, question_id, value, valid_from=..., evidence_ids=[...])`.

When a search finds nothing, record that it was looked for:

```python
d.record_not_found(d.entity_id("Acme"), d.question_id("employees"),
                   query="Acme headcount", notes="No public figure on the site or LinkedIn.")
```

## Corrections

| Situation | Command |
|---|---|
| A newer or better source gives a different value | `ep dossier supersede CLAIM_ID --value ... --valid-from ... --reason ...` plus evidence options |
| The fact stopped being true (left a job, shut down) | `ep dossier end CLAIM_ID --valid-to 2026-06-30 --reason ...` (recorded in the history; current views do not filter by date yet, so the claim still appears in `records` and `claims`) |
| The claim was wrong | `ep dossier retract CLAIM_ID --reason ...` |

Superseded and retracted claims leave the current views and stay in the history: `ep dossier claims --include-closed`. Find claim IDs with `ep dossier claims --kind Company --question employees`.

## Reading

```bash
ep dossier status                       # name, counts, projection state
ep dossier entities --kind Company
ep dossier questions --kind Company
ep dossier claims --kind Company        # current claims with evidence IDs
ep dossier records --kind Company       # one row per entity, current values
ep dossier conflicts                    # contested values and other conflicts
ep dossier export --format matrix-csv --kind Company --output companies.csv
```

Exports are byte-deterministic: the same ledger always gives the same file.

## Versions and the .ep file

The working dossier is a directory. `ep dossier pack acme.ep -m MESSAGE` commits its current state as a new version of `acme.ep`, creating it if needed. Packing the same directory into the same file again keeps one history.

```bash
ep dossier log acme.ep                          # versions, newest first
ep dossier unpack acme.ep acme-march --ref HEAD~2
```

The `.ep` file holds the ledger and artifacts, never the projection. Share or archive the `.ep` file; keep working in the directory.

## Python API

```python
from edsl import Dossier

d = Dossier("AI interviewer market", path="acme")   # create; Dossier.open("acme") reopens
d.kind("Company")
d.entity("Company", "Acme")
d.question("employees", "Company", "Int", label="Employees")
d.record("Acme", "employees", 12, valid_from="2026-01-01",
         source_title="Acme profile", source_type="web", url="https://example.com/acme",
         retrieved_at="2026-01-02", excerpt="Acme has 12 employees.")

d.records("Company")            # list of dicts
d.to_agent_list("Company")      # AgentList: one agent per entity, values as traits
d.to_scenario_list("Company")
d.claims(kind="Company")
d.counts(); d.doctor()

d.git.save("acme.ep", "First pass")
old = Dossier.git.load("acme.ep", ref="HEAD~1")
```

`Dossier()` without `path` works in a temporary directory that is removed with the object. Every ledger operation is also available directly, e.g. `d.supersede_claim(...)`, `d.end_claim_validity(...)`, `d.merge_entities(...)`, and on `d.db`. `to_dict()`/`from_dict()` carry the whole ledger; digests are checked when it is rebuilt.

## Epiq projects

Dossiers use Epiq's ledger format unchanged. Copy an Epiq project into a dossier without modifying it:

```bash
ep dossier from-epiq path/to/epiq-project acme
```
