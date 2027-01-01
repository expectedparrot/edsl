# Multiple surveys in Python

## Reuse a session

Use `results.sql(query, shape="relational")` for a single SQLite query. For repeated queries build the snapshot once. Each `db.sql()` accepts one read-only query and returns an EDSL Dataset. Re-enter the context to pick up source edits.

```python
from edsl import Results

results = Results.load("results.ep")
with results.database(engine="sqlite") as db:
    schema = db.schema()
    inventory = db.sql(schema["examples"]["question_inventory"])
    first_choices = db.sql(schema["examples"]["first_choices"])
print(inventory.to_dicts())
```

Use `engine="duckdb"` for DuckDB. For selected data use `results.database(columns=["answer.*"])`. To persist a single source use `results.to_database("answers.sqlite", columns=["answer.*"])`.

## Compare waves or model runs

Use a shared database for comparisons across related studies with compatible access and retention rules. Keep separate files when those rules differ. Give each Results object a distinct, meaningful name. These names become `result_set_id` values, including when multiple runs used the same survey.

```python
from edsl import Results
from edsl.results import ResultsDatabase

sources = {"pilot": Results.load("pilot.ep"), "main": Results.load("main.ep")}
study = ResultsDatabase(sources)
with study as db:
    counts = db.sql("SELECT result_set_id, interview_count FROM result_sets")
    assert dict(counts.to_list()) == {key: len(rows) for key, rows in sources.items()}
    questions = db.sql("""
        SELECT result_set_id, question_id, question_name, question_type,
               question_text, question_options
        FROM questions ORDER BY question_name, result_set_id, question_id
    """)
print(questions.to_dicts())
```

Inspect wording, scale direction, option order and routing before combining answers. Keep `result_set_id` in grouped summaries. The same question name can represent a ranking in one survey and a checkbox in another. Generic list tables can also contain rows from several surveys, so join back to `interviews` for the source.

To persist the combined data, call `study.to_database("study.sqlite")` outside the context. This builds a new snapshot from the sources. The suffix selects SQLite or DuckDB independently of the session engine. To add a wave, include it in `sources` and build a fresh file. Explicit `columns` apply to every input.

## Check respondent IDs before pairing waves

Interview, agent, scenario and model IDs are local to the database. Agents remain separate across sources. Use a shared study identifier collected in both surveys, such as `"agent.respondent_id"` if present. Check missing IDs and duplicates in each wave before joining.

```sql
SELECT result_set_id, "agent.respondent_id" AS respondent_id, COUNT(*) AS interviews
FROM interviews
GROUP BY result_set_id, "agent.respondent_id"
HAVING "agent.respondent_id" IS NULL
    OR TRIM(CAST("agent.respondent_id" AS VARCHAR)) = ''
    OR COUNT(*) > 1
```

Repeated IDs can reflect multiple models, scenarios or iterations. Establish the intended pairing keys first. Count unmatched IDs on both sides before reporting paired results. Generated agent names and row order cannot establish identity.
