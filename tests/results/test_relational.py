import json
import sqlite3
from contextlib import closing

import pytest
from click.testing import CliRunner

from edsl import Agent, Model, QuestionList, Results, Scenario, Survey
from edsl.__main__ import app
from edsl.results import Result


def interviews(*answers):
    survey = Survey(
        [QuestionList(question_name="trips", question_text="Where did you go?")]
    )
    return Results(
        survey=survey,
        data=[
            Result(
                agent=Agent(name="007"),
                scenario=Scenario(),
                model=Model("test"),
                iteration=i,
                survey=survey,
                answer={"trips": trips},
            )
            for i, trips in enumerate(answers)
        ],
    )


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_nested_lists(engine, tmp_path):
    driver = sqlite3 if engine == "sqlite" else pytest.importorskip("duckdb")
    path = tmp_path / f"trips.{engine}"
    first = [
        {"city": "Paris", "tags": ["a", "a"], "score": 4},
        {"city": "Tokyo", "tags": [], "score": 3.5},
    ]
    results = interviews(first, [], None, [{"city": "Lima", "tags": ["b", None]}])
    results[0].answer["modes"] = ["bus", "rail"]
    counts = results.to_database(path)
    assert counts == {
        "result_sets": 1,
        "agents": 4,
        "agent_traits": 0,
        "scenarios": 1,
        "scenario_fields": 0,
        "models": 1,
        "model_parameters": len(results[0].model.parameters),
        "prompts": 0,
        "raw_responses": 0,
        "validations": 0,
        "exceptions": 0,
        "inference_usage": 0,
        "interviews": 4,
        "answer__trips": 3,
        "answer__trips__tags": 4,
        "answer__modes": 2,
        "questions": 2,
        "question_options": 0,
        "responses": 5,
        "response_items": 0,
        "transcript_turns": 0,
    }
    with closing(driver.connect(str(path))) as db:
        cells = db.execute(
            'SELECT "answer.trips" FROM interviews ORDER BY _id'
        ).fetchall()
        assert json.loads(cells[0][0]) == first
        assert cells[1:3] == [("[]",), (None,)]
        assert (
            db.execute(
                """
            SELECT i."agent.name", i."iteration.iteration", v."value.city",
                   v."value.score", t._index, t.value
            FROM interviews i
            JOIN answer__trips v ON v._parent_id = i._id
            LEFT JOIN answer__trips__tags t ON t._parent_id = v._id
            ORDER BY i._id, v._index, t._index
        """
            ).fetchall()
            == [
                ("007", 0, "Paris", 4, 0, "a"),
                ("007", 0, "Paris", 4, 1, "a"),
                ("007", 0, "Tokyo", 3.5, None, None),
                ("007", 3, "Lima", None, 0, "b"),
                ("007", 3, "Lima", None, 1, None),
            ]
        )
        if engine == "sqlite":
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []
            assert db.execute(
                "PRAGMA foreign_key_list(answer__trips__tags)"
            ).fetchone()[2:5] == (
                "answer__trips",
                "_parent_id",
                "_id",
            )


def test_lists_with_mixed_values_and_nested_arrays(tmp_path):
    values = ["007", 7, False, 2**70, [1, 2], [], [3]]
    results = interviews(values)
    results[0].scenario["settings"] = {'a"b': ["yes"], "A": [1], "a": [2]}
    path = tmp_path / "trips.sqlite"
    counts = results.to_database(path)
    assert counts["scenario__settings__A"] == counts["scenario__settings__a_2"] == 1
    with closing(sqlite3.connect(path)) as db:
        assert db.execute(
            'SELECT value FROM "scenario__settings__a""b"'
        ).fetchone() == ("yes",)
        assert (
            db.execute(
                """
            SELECT p._index, c._index, c.value FROM answer__trips p
            JOIN answer__trips__items c ON c._parent_id = p._id
            ORDER BY p._index, c._index
        """
            ).fetchall()
            == [(4, 0, 1), (4, 1, 2), (6, 0, 3)]
        )
        items = db.execute("SELECT value FROM answer__trips ORDER BY _index")
        assert [json.loads(value) for (value,) in items] == values


def test_empty_and_failed_exports(tmp_path):
    path = tmp_path / "empty.sqlite"
    counts = interviews().to_database(path)
    assert counts.pop("result_sets") == 1
    assert counts["interviews"] == 0 and not any(counts.values())
    previous = path.read_bytes()
    with pytest.raises(FileExistsError):
        interviews([]).to_database(path)
    assert path.read_bytes() == previous
    bad = tmp_path / "bad.sqlite"
    with pytest.raises(ValueError):
        interviews([float("nan")]).to_database(bad)
    assert not bad.exists()


def test_cli_database_export(tmp_path):
    source = tmp_path / "input.ep"
    interviews([], ["rail"]).git.save(source, sync_coop=False)
    path = tmp_path / "output.sqlite"
    args = [
        "results",
        "export",
        str(source),
        "--column",
        "answer.trips",
        "--limit",
        "1",
        "-o",
        str(path),
    ]
    runner = CliRunner()
    for option in (["--long"], ["--header", "answer.trips", "Trips"]):
        failed = runner.invoke(app, args + option)
        assert failed.exit_code == 2 and json.loads(failed.output)["status"] == "error"
        assert not path.exists()
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)
    assert receipt["status"] == "ok" and not receipt["warnings"]
    assert receipt["data"]["tables"] == {
        "result_sets": 1,
        "agents": 0,
        "agent_traits": 0,
        "scenarios": 0,
        "scenario_fields": 0,
        "models": 0,
        "model_parameters": 0,
        "prompts": 0,
        "raw_responses": 0,
        "validations": 0,
        "exceptions": 0,
        "inference_usage": 0,
        "interviews": 1,
        "answer__trips": 0,
        "questions": 1,
        "question_options": 0,
        "responses": 1,
        "response_items": 0,
        "transcript_turns": 0,
    }
    assert set(receipt["data"]["views"]) == {
        "rankings",
        "allocations",
        "selections",
        "matrix_responses",
        "interview_turns",
        "inference_calls",
    }
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT * FROM interviews").fetchall() == [(1, "[]")]
        assert db.execute("SELECT value FROM answer__trips").fetchall() == []


@pytest.mark.parametrize(
    "options, expected",
    [
        (["--limit", "1"], [(None,)]),
        (["--limit", "0"], []),
        (["--filter", "iteration.iteration == 8"], []),
        (["--filter", "iteration.iteration == 1"], [('["rail"]',)]),
    ],
)
def test_cli_projection_resolves_before_filter_and_limit(tmp_path, options, expected):
    rows = interviews([], ["rail"])
    del rows[0].answer["trips"]
    source = tmp_path / "input.ep"
    rows.git.save(source, sync_coop=False)
    path = tmp_path / "output.sqlite"
    result = CliRunner().invoke(
        app,
        [
            "results",
            "export",
            str(source),
            "--column",
            "answer.trips",
            *options,
            "-o",
            str(path),
        ],
    )
    assert result.exit_code == 0, result.output
    with closing(sqlite3.connect(path)) as db:
        assert (
            db.execute('SELECT "answer.trips" FROM interviews').fetchall() == expected
        )
        assert [col[1] for col in db.execute("PRAGMA table_info(interviews)")] == [
            "_id",
            "answer.trips",
        ]
        assert db.execute("SELECT COUNT(*) FROM responses").fetchone() == (
            sum(row[0] is not None for row in expected),
        )


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_question_views(engine, tmp_path):
    driver = sqlite3 if engine == "sqlite" else pytest.importorskip("duckdb")
    from edsl import Question

    types = [
        "rank",
        "top_k",
        "budget",
        "demand",
        "distribution",
        "matrix",
        "checkbox_matrix",
        "matrix_with_text",
        "side_by_side",
        "interview",
        "group_discussion",
    ]
    questions = [Question.example(kind) for kind in types]
    survey = Survey(questions)
    row = interviews([])[0]
    row.data["question_to_attributes"] = survey.question_to_attributes()
    values = {
        "rank": {"ranking": ["Pizza", "Salad"], "choice_values": {"Pizza": 0}},
        "top_k": ["banana", "apple"],
        "budget": [{"Salad": 0}, {"Pizza": 100}],
        "demand": [10, 8, 5, 2],
        "distribution": {"a": 0.25, "b": 0.75, "c": 0},
        "matrix": {"1 child": 3},
        "checkbox_matrix": {"Monday": ["Reading", "Cooking"], "Tuesday": []},
        "matrix_with_text": {"Speed": 2, "Support": {"choice": 1, "text": "slow"}},
        "side_by_side": {"Walking": {"distance": {"km": 1.5}, "frequency": "Daily"}},
        "interview": [
            {"role": "interviewer", "text": "Why?"},
            {
                "role": "respondent",
                "content": [
                    {"type": "text", "text": "one"},
                    {"type": "audio"},
                    {"type": "text", "text": "two"},
                ],
            },
        ],
        "group_discussion": [
            {
                "speaker": "chair",
                "round": 2,
                "stage": "final",
                "kind": "caucus",
                "private_to": ["chair"],
                "content": [{"type": "text", "text": "agree"}],
            }
        ],
    }
    row.data["answer"] = {q.question_name: values[q.question_type] for q in questions}
    path = tmp_path / f"test.{engine}"
    Results(survey=survey, data=[row]).to_database(path)
    with closing(driver.connect(str(path))) as db:

        def query(sql):
            return db.execute(sql).fetchall()

        assert query(
            "SELECT rank, option, choice_value FROM rankings ORDER BY rank"
        ) == [(1, "Pizza", "0"), (2, "Salad", None)]
        assert query("SELECT option FROM selections ORDER BY position") == [
            ("banana",),
            ("apple",),
        ]
        assert query(
            "SELECT option, allocation FROM allocations WHERE question_type='budget' ORDER BY position"
        ) == [("Salad", 0), ("Pizza", 100)]
        assert (
            query(
                """SELECT a.option, a.allocation FROM allocations a
               JOIN question_options o USING (question_id, option)
               WHERE a.question_type='demand' AND a.position=2"""
            )
            == [("$2.00", 8)]
        )
        assert query(
            "SELECT sum(allocation) FROM allocations WHERE question_type='distribution'"
        ) == [(1,)]
        assert (
            query(
                """SELECT m.item, m.numeric_value, o.label FROM matrix_responses m
                      JOIN question_options o ON o.question_id=m.question_id AND o.option=m.choice
                      WHERE question_type='matrix'"""
            )
            == [("1 child", 3, "Neutral")]
        )
        assert query(
            "SELECT item, choice FROM matrix_responses WHERE question_type='checkbox_matrix' ORDER BY position"
        ) == [("Monday", "Reading"), ("Monday", "Cooking")]
        assert query(
            "SELECT choice, text FROM matrix_responses WHERE item='Support'"
        ) == [("1", "slow")]
        assert query(
            "SELECT column_name, numeric_value FROM matrix_responses WHERE field_name='km'"
        ) == [("distance", 1.5)]
        assert query(
            "SELECT turn,speaker,text FROM interview_turns WHERE question_type='interview' ORDER BY turn"
        ) == [(1, "interviewer", "Why?"), (2, "respondent", "one\ntwo")]
        assert query(
            "SELECT speaker,text,stage,kind,round_number,private_to FROM interview_turns WHERE question_type='group_discussion'"
        ) == [("chair", "agree", "final", "caucus", 2, '["chair"]')]


def test_question_versions_and_projection(tmp_path):
    results = interviews(["bus"], ["rail"], None, [70, 30])
    for row, kind in zip(results, ["rank", "top_k", "rank", "budget"]):
        row.answer["other"] = "excluded"
        row["question_to_attributes"]["trips"] = {
            "question_type": kind,
            "question_text": "How?",
            "question_options": ["bus", "rail"],
        }
    results[2]["randomization"]["exposure_events"] = {"trips": {"presented": False}}
    results[3]["randomization"].update(
        {
            "exposure_events": {"trips": {"presented": True}},
            "presented_options": {"trips": ["rail", "bus"]},
        }
    )
    path = tmp_path / "selected.sqlite"
    counts = results.to_database(path, columns=["answer.trips"])
    assert counts["questions"] == 3 and counts["responses"] == 4
    with closing(sqlite3.connect(path)) as db:
        assert db.execute(
            "SELECT DISTINCT question_name,question_text FROM questions"
        ).fetchall() == [("trips", "How?")]
        assert db.execute("SELECT interview_id,option FROM rankings").fetchall() == [
            (1, "bus")
        ]
        assert db.execute("SELECT interview_id,option FROM selections").fetchall() == [
            (2, "rail")
        ]
        assert db.execute(
            "SELECT presented, answer_json FROM responses WHERE interview_id=3"
        ).fetchone() == (0, None)
        assert db.execute(
            "SELECT option, allocation FROM allocations ORDER BY position"
        ).fetchall() == [("rail", 70), ("bus", 30)]
    context = results.to_database(tmp_path / "context.sqlite", columns=["agent.name"])
    assert (
        context["questions"] == context["responses"] == context["response_items"] == 0
    )


def test_relational_sql_schema_and_file_agree(tmp_path):
    results = interviews([{"city": "Lima", 'a"b': ["work", "food"]}], [], None)
    for row in results:
        row.answer["picks"] = ["rail", "bus"]
        row["question_to_attributes"]["picks"] = {"question_type": "rank"}

    schema = results.database_schema()
    json.dumps(schema)
    counts = results.to_database(tmp_path / "export.sqlite")
    assert {
        name: table["row_count"] for name, table in schema["tables"].items()
    } == counts
    assert schema["views"]["rankings"]["row_count"] == 6
    assert schema["views"]["rankings"]["column_types"]["rank"] == "BIGINT"
    assert schema["tables"]["responses"]["primary_key"] == [
        "interview_id",
        "question_id",
    ]
    assert schema["tables"]["response_items"]["foreign_keys"] == [
        {
            "columns": ["interview_id", "question_id"],
            "references": "responses",
            "referenced_columns": ["interview_id", "question_id"],
        }
    ]
    child = schema["tables"]['answer__trips__a"b']
    assert child["foreign_keys"][0]["references"] == "answer__trips"
    assert results.sql(child["example_query"], shape="relational").to_list() == [
        (1, 0, "work"),
        (1, 1, "food"),
    ]
    queries = [
        *schema["examples"].values(),
        *(
            t["example_query"]
            for t in schema["tables"].values()
            if "example_query" in t
        ),
    ]
    with closing(sqlite3.connect(tmp_path / "export.sqlite")) as db:
        for statement in queries:
            dataset = results.sql(statement, shape="relational")
            cursor = db.execute(statement)
            assert dataset.keys() == [col[0] for col in cursor.description]
            assert list(dataset.iter_dicts(remove_prefix=False)) == [
                dict(zip(dataset.keys(), row)) for row in cursor
            ]

    subset = results.database_schema(columns="answer.picks")
    assert "answer__trips" not in subset["tables"]
    assert subset["tables"]["interviews"]["columns"] == ["_id", "answer.picks"]
    assert results.sql(
        schema["examples"]["first_choices"],
        shape="relational",
        columns=["answer.picks"],
    ).to_list() == [("results", "picks", "rail", 3)]
    assert results.sql(
        "SELECT option, rank FROM rankings WHERE interview_id=1",
        shape="relational",
        transpose_by="option",
    ).to_dicts() == [{"rail": 1, "bus": 2}]
    assert results.sql("SELECT COUNT(*) AS n FROM self").to_list() == [3]
    assert results.sql("SELECT COUNT(*) AS n FROM self", shape="long").to_list()[0] > 3


def test_relational_sql_empty_and_read_only():
    results = interviews()
    assert results.database_schema()["tables"]["interviews"]["row_count"] == 0
    assert results.sql(
        "SELECT count(*) AS n FROM responses", shape="relational"
    ).to_list() == [0]
    with pytest.raises(sqlite3.DatabaseError):
        results.sql("DELETE FROM interviews", shape="relational")
    with pytest.raises(sqlite3.OperationalError, match="no such column"):
        results.sql('SELECT "wrong" FROM interviews', shape="relational")
    with pytest.raises(ValueError, match="unique"):
        results.sql("SELECT 1 AS a, 2 AS a", shape="relational")


def test_cli_relational_queries_and_describe(tmp_path):
    source = tmp_path / "trips.ep"
    results = interviews(["rail", "bus"], ["bus"])
    results[0].scenario["wave"] = "before"
    results[1].scenario["wave"] = "after"
    results.git.save(source, sync_coop=False)
    before = source.read_bytes()
    runner = CliRunner()
    args = ["results", "sql", str(source), "--relational"]

    def call(*flags, code=0):
        reply = runner.invoke(app, [*args, *flags])
        assert reply.exit_code == code, reply.output
        value = json.loads(reply.output)
        assert value["status"] == ("error" if code else "ok")
        return value

    described = call("--describe")["data"]
    assert described == results.database_schema()
    paired = call(
        "--pair",
        "answer.trips",
        "--across",
        "scenario.wave",
        "--on",
        "agent.name",
        "--describe",
    )
    assert paired["data"]["tables"]["pairs"]["row_count"] == 1
    assert call("--query", described["examples"]["question_inventory"])["data"][
        "rows"
    ] == [
        {
            "result_set_id": "results",
            "question_name": "trips",
            "question_type": "list",
            "records": 2,
        }
    ]
    assert call(
        "--query", described["tables"]["answer__trips"]["example_query"], "--limit", "1"
    )["data"]["truncated"]
    assert (
        call("--column", "agent.name", "--describe")["data"]["tables"]["questions"][
            "row_count"
        ]
        == 0
    )
    roster = tmp_path / "roster.csv"
    roster.write_text("name,region\n007,West\n")
    out = tmp_path / "out.csv"
    saved = call(
        "--table",
        "roster",
        str(roster),
        "--as",
        "people",
        "--exposure",
        "trips",
        "--query",
        """SELECT region, t.value, p.[has_answer.trips] AS replied
                    FROM people p JOIN roster ON p.[agent.name]=roster.name
                    JOIN answer__trips t ON p._id=t._parent_id ORDER BY p._id,t._index""",
        "-o",
        str(out),
        "--preview-rows",
        "1",
    )
    assert saved["data"]["row_count"] == 3
    assert out.read_text().splitlines() == [
        "region,value,replied",
        "West,rail,1",
        "West,bus,1",
        "West,bus,1",
    ]
    call("--query", "DELETE FROM interviews", "-o", str(out), code=5)
    assert len(out.read_text().splitlines()) == 4
    assert call("--query", "SELECT * FROM self", code=5)["error"][
        "suggestion"
    ].startswith("Use interviews")
    assert source.read_bytes() == before
    invalid = runner.invoke(
        app,
        [
            "results",
            "sql",
            "--relational",
            "--table",
            "trips",
            str(source),
            "--describe",
        ],
    )
    assert (
        invalid.exit_code == 2
        and json.loads(invalid.output)["error"]["code"] == "USAGE_ERROR"
    )
