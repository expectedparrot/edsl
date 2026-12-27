# KnowledgeBase detailed guide

## Contents

- [Concepts](#concepts)
- [Field types](#field-types)
- [Recording claims](#recording-claims)
- [Corrections](#corrections)
- [Reading](#reading)
- [Dates](#dates)
- [Versions and the .ep file](#versions-and-the-ep-file)
- [Source snapshots](#source-snapshots)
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

Each write is one immutable transaction with an ID, actor, timestamp and SHA-256 digest. The SQLite projection under `.knowledge/` is disposable and is rebuilt from the transactions when it is missing or stale.

## Field types

`--type` takes `String`, `URL`, `Image`, `Date`, `DateTime`, `Year`, `Interval[Date]`, `Int`, `Float`, `Probability`, `Bool`, `Json`, `Enum[a,b,c]`, `Quantity[unit]`, `Distribution[Float]`, `Distribution[Enum[a,b]]` or `Ref[Kind]`. Values are validated on write. `--cardinality many` allows a list, such as several founders:

```bash
ep knowledge kind Person
ep knowledge question founders --for Company --type "Ref[Person]" --cardinality many
```

A `Ref[Kind]` value is an entity of that kind, given by name, alias or ID: one entity for cardinality `one`, a list for `many`. Values are checked when written: a wrong type, an unknown entity or an entity of another kind is rejected with `value_type_error`, `entity_not_found` or `cardinality_mismatch`. In `records` and EDSL exports a reference shows the entity's name.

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
| The value changed (new job, new headcount) | `ep knowledge end CLAIM_ID --valid-to 2026-03-01 --reason ...`, then `record` the new value with `--valid-from 2026-03-01` |
| The fact stopped being true, with no replacement (company shut down) | `ep knowledge end CLAIM_ID --valid-to 2026-06-30 --reason ...` |
| The claim was wrong; here is the right value | `ep knowledge supersede CLAIM_ID --value ... --valid-from ... --reason ...` plus evidence options |
| The claim was wrong | `ep knowledge retract CLAIM_ID --reason ...` |

`end` keeps the claim: it was true until `valid_to`, so it still shows for earlier dates. Superseded and retracted claims leave every view and stay in the history: `ep knowledge claims --include-closed` lists them with `closed` set. Find claim IDs with `ep knowledge claims --kind Company --question employees`.

## Reading

```bash
ep knowledge status                       # name, counts, projection state
ep knowledge entities --kind Company
ep knowledge questions --kind Company
ep knowledge claims --kind Company        # all open claims, with evidence IDs and valid_to
ep knowledge records --kind Company       # one row per entity, values true now
ep knowledge conflicts                    # competing values (different values valid at once) and other conflicts
ep knowledge export --format matrix-csv --kind Company --output companies.csv
ep knowledge export --format html --output acme.html   # explorer of every kind
```

Exports are byte-deterministic: the same ledger and options always give the same file. (The html export defaults to "now", so give `--valid-at` for a repeatable file.)

The html export is a single read-only page with the data embedded; it needs no server and makes no network requests. Its tabs are Data (one searchable table per kind; click a value for its claims, quoted excerpts and source links; contested values are highlighted), Evidence, Review, History and About (counts and integrity findings, including competing values). It takes `--kind`, `--valid-at`, `--known-at` and `--any-time` like `records`; in Python, `d.to_html("acme.html")`.

## Dates

Each claim has a valid time (`valid_from`, and `valid_to` once ended) and a transaction time (when it was recorded). Two options select by them:

| Option | Shows | Default |
|---|---|---|
| `--valid-at DATE` | Claims true at DATE: `valid_from` on or before it, `valid_to` after it | "now" for `records` and EDSL exports; no filter for `claims` and file exports |
| `--known-at DATE` | Only what had been recorded by DATE: later claims, ends and corrections are ignored | Everything recorded |
| `--any-time` | Every open claim, whatever its dates | Off |

```bash
ep knowledge records --kind Person                                   # true now
ep knowledge records --kind Person --valid-at 2025-06-01             # true in June 2025
ep knowledge records --kind Person --known-at 2026-01-01             # as the knowledge base stood on 1 January
ep knowledge export --format agent-list --kind Person --valid-at 2025-06-01 --output people-2025.ep
```

`--known-at` answers audit questions such as "what did we believe when we selected these people". It replays claims, ends and corrections; entity names, merges and visibility come from the whole ledger.

## Versions and the .ep file

A knowledge base is one `.ep` file, a Git history of its ledger. Every command accepts it as `--path acme.ep`: reads load it, and each successful write is saved as a new version named after the command (`ep knowledge record`, ...). A failed write leaves the file unchanged. `ep knowledge init acme.ep --name NAME` creates one.

```bash
ep knowledge log acme.ep                          # versions, newest first
ep knowledge unpack acme.ep acme-march --ref HEAD~2
```

Each write to a `.ep` file reads and rewrites the file, so for a long batch (a script recording hundreds of claims) unpack to a directory, write there with `--path DIR`, and `ep knowledge pack acme.ep -m MESSAGE` once at the end. Packing the same directory into the same file again keeps one history. In Python, `KnowledgeBase.git.load("acme.ep")` and `d.git.save("acme.ep", message)` do the same.

The `.ep` file holds the ledger and artifacts, never the projection (which is rebuilt on load).

## Source snapshots

`capture_evidence(..., snapshot=bytes, snapshot_media_type="text/html")` (or `record`, or `--snapshot FILE` on `record` and `supersede`) keeps a copy of the source in the knowledge base's content-addressed artifact store and records its digest, size and media type under the evidence's `capture.snapshot`. The copy travels in the `.ep` file, so the knowledge base alone shows what each excerpt was quoted from. `d.snapshot(evidence_id)` or `ep knowledge snapshot EVIDENCE_ID -o FILE` returns the bytes; `doctor` fails if a recorded snapshot is missing or altered. One copy serves any number of evidence items quoting the same source.

## Python API

```python
from edsl import KnowledgeBase

kb = KnowledgeBase("AI interviewer market", path="acme")   # create; KnowledgeBase.open("acme") reopens
kb.kind("Company")
kb.entity("Company", "Acme")
kb.question("employees", "Company", "Int", label="Employees")
kb.record("Acme", "employees", 12, valid_from="2026-01-01",
         source_title="Acme profile", source_type="web", url="https://example.com/acme",
         retrieved_at="2026-01-02", excerpt="Acme has 12 employees.")

kb.records("Company")            # list of dicts, values true now
kb.records("Company", valid_at="2025-06-01", known_at="2026-01-01")
kb.to_agent_list("Company")      # AgentList: one agent per entity, values as traits
kb.to_scenario_list("Company")
kb.claims(kind="Company")
kb.counts()
kb.doctor()

kb.git.save("acme.ep", "First pass")
kb.kind("Market")
kb.git.save("acme.ep", "Add markets")
old = KnowledgeBase.git.load("acme.ep", ref="HEAD~1")
```

Build scripts can be rerun: `kind()`, `question()` with the same definition, and `entity()` with an existing `entity_id` write nothing the second time. For claims and evidence, pass an `idempotency_key` (distinct per write) to `assert_claim`/`capture_evidence`; reusing a key for a different request is an error.

`KnowledgeBase()` without `path` works in a temporary directory that is removed with the object. Every ledger operation is also available directly, e.g. `kb.supersede_claim(...)`, `kb.end_claim_validity(...)`, `kb.merge_entities(...)`, and on `kb.db`. After `kb.merge_entities(duplicate_id, kept_id, reason)`, the duplicate's claims count for the kept entity and its name resolves to it; `kb.add_entity_alias(id, alias)` makes another name resolve too. `to_dict()`/`from_dict()` carry the whole ledger; digests are checked when it is rebuilt.

## Epiq projects

Knowledge bases use Epiq's ledger format unchanged. Copy an Epiq project into a knowledge base without modifying it:

```bash
ep knowledge from-epiq path/to/epiq-project acme
```
