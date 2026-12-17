from collections import Counter
import csv
import json

from click.testing import CliRunner

from edsl import Dataset, Results
from edsl.__main__ import app


def test_sql_keeps_native_text_numbers_null_and_nested_values():
    ds = Dataset(
        [
            {"scenario.site": ["07", "007", "", None]},
            {'answer."rating"': [0, 7, 10, None]},
            {"answer.tags": [["A", "C"], [], {}, None]},
        ]
    )
    rows = ds.sql(
        'SELECT [scenario.site] AS site, typeof([answer."rating"]) AS t, [answer.tags] AS tags FROM self ORDER BY rowid',
        remove_prefix=False,
    ).to_dicts()
    assert [(r["site"], r["t"]) for r in rows] == [
        ("07", "integer"),
        ("007", "integer"),
        ("", "integer"),
        (None, "null"),
    ]
    assert json.loads(rows[0]["tags"]) == ["A", "C"]
    assert rows[-1]["tags"] is None


def test_cli_preview_csv_and_failure_preserve_output(tmp_path):
    results = Results.example()
    src = tmp_path / "input.ep"
    results.git.save(src, sync_coop=False)
    original = src.read_bytes()
    runner = CliRunner()
    args = ["results", "sql", str(src)]

    def invoke(flags, code=0):
        r = runner.invoke(app, args + flags)
        assert r.exit_code == code, r.output
        return json.loads(r.output)

    assert invoke(["--query", "SELECT value FROM json_each('[2,3]')"])["data"]["rows"] == [{"value": 2}, {"value": 3}]
    qry = "SELECT [answer.how_feeling] AS feeling FROM self ORDER BY rowid"
    got = invoke(["--query", qry, "--limit", "2"])["data"]
    assert got["truncated"] and len(got["rows"]) == 2
    saved = tmp_path / "new/report.csv"
    query_file = tmp_path / "report.sql"
    query_file.write_text(qry)
    receipt = invoke(
        [
            "--query-file",
            str(query_file),
            "--output",
            str(saved),
            "--column",
            "answer.how_feeling",
        ]
    )["data"]
    with saved.open(newline="") as stream:
        assert list(csv.reader(stream)) == [
            ["feeling"],
            ["OK"],
            ["Great"],
            ["Terrible"],
            ["OK"],
        ]
    assert receipt["row_count"] == 4
    previous = saved.read_bytes()
    for bad in (
        "DELETE FROM self",
        "SELECT [answer.missing] FROM self",
        "SELECT 1 AS a,2 AS a",
    ):
        assert invoke(["--query", bad, "-o", str(saved)], 5)["status"] == "error"
        assert saved.read_bytes() == previous
    assert (
        invoke(["--query", "SELECT 1", "--query-file", str(query_file)], 2)["status"]
        == "error"
    )
    combined = "SELECT 'ZZ' AS label UNION ALL SELECT 'Total'"
    custom_order = " ORDER BY label = 'Total', label"
    failure = invoke(["--query", combined + custom_order, "-o", str(saved)], 5)
    assert "SELECT * FROM (" in failure["error"]["suggestion"]
    assert saved.read_bytes() == previous
    fixed = invoke(["--query", "SELECT * FROM (" + combined + ")" + custom_order])
    assert fixed["data"]["rows"] == [{"label": "ZZ"}, {"label": "Total"}]
    assert src.read_bytes() == original


def test_export_preview_matches_csv_and_preserves_unseen_rows(tmp_path):
    results = tmp_path / "visits.ep"
    Results.example().git.save(results, sync_coop=False)
    report = tmp_path / "board.csv"
    runner = CliRunner()
    query = """SELECT '007' AS code, 'bus, "rail"' || char(10) || 'walk' AS note,
               NULL AS estimate, 0 AS voters UNION ALL SELECT '008', '', 33.5, 9"""
    def export(statement, *args):
        result = runner.invoke(app, ["results", "sql", str(results), "--query", statement,
                                     "--output", str(report), *args])
        assert result.exit_code == 0, result.output
        return json.loads(result.output)["data"]

    assert "preview" not in export(query)
    original = report.read_bytes()
    assert "preview" not in export(query, "--preview-rows", "0")
    assert report.read_bytes() == original
    with report.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    for size in [1, 2, 5]:
        receipt = export(query, "--preview-rows", str(size))
        assert receipt["row_count"] == 2
        assert receipt["preview"] == {"rows": rows[:size], "truncated": size < 2}
        assert report.read_bytes() == original
    for extra in [["--limit", "1"], ["--preview-rows", "-1"]]:
        invalid = runner.invoke(app, ["results", "sql", str(results), "--query", query, "--output", str(report), *extra])
        assert invalid.exit_code == 2
        assert report.read_bytes() == original
    receipt = export("SELECT 1 AS stops WHERE 0", "--preview-rows", "2")
    assert receipt["preview"] == {"rows": [], "truncated": False}
    assert report.read_text().splitlines() == ["stops"]


def test_join_multiple_inputs_preserves_types_and_input_files(tmp_path):
    src = tmp_path / "wave.ep"
    Results.example().git.save(src, sync_coop=False)
    csv_path = tmp_path / "roster.csv"
    csv_path.write_text('code,"Display name"\n007,"Depot, north"\n07,Annex\n7,Other\n')
    args = [
        "results",
        "sql",
        str(src),
        "--table",
        "roster",
        str(csv_path),
        "--table",
        "followup",
        str(src),
    ]
    qry = """SELECT r.code, r.[Display name] AS name, COUNT(*) AS n FROM self AS s
        JOIN followup AS f ON f.rowid = s.rowid
        JOIN roster AS r ON r.code = '007' GROUP BY r.code, name"""
    runner = CliRunner()
    result = runner.invoke(app, [*args, "--query", qry])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["rows"] == [
        {"code": "007", "name": "Depot, north", "n": 4}
    ]
    original = csv_path.read_bytes()
    for extra in (
        ["--table", "SELF", str(src)],
        ["--table", "ROSTER", str(src)],
        ["--table", "sqlite_test", str(src)],
        ["--output", str(csv_path)],
    ):
        bad = runner.invoke(app, [*args, "--query", qry, *extra])
        assert bad.exit_code == 2
        assert csv_path.read_bytes() == original
    target = tmp_path / "report.csv"
    target.write_text("previous report\n")
    for contents in [
        "a,A\n1,2\n",
        "a,\n1,2\n",
        'a,b\n"line\nbreak",ok\nshort\n',
        'a,b\n"unclosed,field\n',
    ]:
        csv_path.write_text(contents)
        error = runner.invoke(app, [*args, "--query", qry, "--output", str(target)])
        assert (
            error.exit_code == 5
            and "roster" in json.loads(error.output)["error"]["message"]
        )
        assert target.read_text() == "previous report\n"


def test_primary_name_matches_an_existing_query_without_reloading(tmp_path):
    src = tmp_path / "spring.ep"
    Results.example().git.save(src, sync_coop=False)
    runner = CliRunner()
    args = ["results", "sql", str(src), "--as", "spring"]
    query = "SELECT COUNT(*) AS n FROM spring WHERE [answer.how_feeling] IS NOT NULL"
    result = runner.invoke(
        app, [*args, "--query", query, "--column", "answer.how_feeling"]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["rows"] == [{"n": 4}]
    clash = runner.invoke(app, [*args, "--table", "Spring", str(src), "--query", query])
    assert clash.exit_code == 2


def test_stale_quoted_field_cannot_count_every_row_or_replace_report(tmp_path):
    src = tmp_path / "saved wave.ep"
    Results.example().git.save(src, sync_coop=False)
    dest = tmp_path / "published.csv"
    dest.write_text("previous report\n")
    query = tmp_path / "monthly.sql"
    query.write_text('SELECT count("answer.how_feelin") AS recorded FROM self')
    result = CliRunner().invoke(
        app, ["results", "sql", str(src), "--query-file", str(query), "--output", str(dest)]
    )
    assert result.exit_code == 5, result.output
    err = json.loads(result.output)["error"]
    assert "no such column" in err["message"]
    assert "answer.how_feeling" in err["suggestion"]
    assert dest.read_text() == "previous report\n"


def test_strict_names_preserve_sql_literals_comments_and_aliases(monkeypatch):
    import sqlite3

    import pytest

    from edsl.cli_commands.results_sql import _check_quoted_columns

    for legacy in (False, True):
        if legacy:
            monkeypatch.delattr(sqlite3, "SQLITE_DBCONFIG_DQS_DML", raising=False)
        with sqlite3.connect(":memory:") as conn:
            query = """/* "absent" */ ; -- "absent"
            WITH sample("odd`column", [strange"name]) AS (VALUES (3, 'it''s "fine"'))
            SELECT "odd`column" AS "x""y", [strange"name], count("odd`column")
            FROM sample GROUP BY "x""y" """
            _check_quoted_columns(conn, query)
            result = conn.execute(query)
            assert result.fetchone() == (3, 'it\'s "fine"', 1)
            assert [c[0] for c in result.description] == ['x"y', 'strange"name', 'count("odd`column")']
            derived = 'SELECT s.[count("id")] FROM (SELECT count("id") FROM (SELECT 1 AS id)) AS s'
            _check_quoted_columns(conn, derived)
            assert conn.execute(derived).fetchone() == (1,)
            _check_quoted_columns(conn, '/* "skip" */ EXPLAIN SELECT 1 AS "step"')
            with pytest.raises(sqlite3.OperationalError, match="no such column"):
                bad = 'SELECT COUNT("typo")'
                _check_quoted_columns(conn, bad)
                conn.execute(bad)
            mixed_scopes = 'SELECT s.[count("id")], "id" FROM (SELECT count("id") FROM (SELECT 1 AS id)) AS s'
            with pytest.raises(sqlite3.OperationalError, match="no such column"):
                _check_quoted_columns(conn, mixed_scopes)
                conn.execute(mixed_scopes)
            quoted_typo = 'SELECT "count(""id"")" FROM (SELECT 1 AS [count(`id`)])'
            with pytest.raises(sqlite3.OperationalError, match="no such column"):
                _check_quoted_columns(conn, quoted_typo)
                conn.execute(quoted_typo)


def test_dotted_column_error_supplies_executable_identifier(tmp_path):
    src = tmp_path / "feedback.ep"
    Results.example().git.save(src, sync_coop=False)
    runner = CliRunner()
    for unquoted, corrected in [
        ("answer.how_feeling", '"answer.how_feeling"'),
        ("s.answer.how_feeling", '"s"."answer.how_feeling"'),
    ]:
        args = ["results", "sql", str(src), "--query"]
        bad = runner.invoke(app, [*args, f"SELECT {unquoted} FROM self AS s"])
        assert bad.exit_code == 5
        assert corrected in json.loads(bad.output)["error"]["suggestion"]
        good = runner.invoke(app, [*args, f"SELECT {corrected} FROM self AS s"])
        assert good.exit_code == 0, good.output


def test_column_hint_respects_named_input(tmp_path):
    src = tmp_path / "wave.ep"
    Results.example().git.save(src, sync_coop=False)
    roster = tmp_path / "roster.csv"
    roster.write_text("how_feeling,id\nOK,1\n")
    runner = CliRunner()
    args = ["results", "sql", str(src), "--table", "roster", str(roster), "--query"]
    query = "SELECT ROSTER.answer.how_feeling AS feeling FROM roster JOIN self AS s ON s.rowid = roster.id"
    result = runner.invoke(app, [*args, query])
    assert result.exit_code == 5
    hint = json.loads(result.output)["error"]["suggestion"]
    corrected = '"roster"."how_feeling"'
    assert corrected in hint
    assert '"roster"."answer.how_feeling"' not in hint
    result = runner.invoke(app, [*args, query.replace("ROSTER.answer.how_feeling", corrected)])
    assert result.exit_code == 0
    assert json.loads(result.output)["data"]["rows"] == [{"feeling": "OK"}]

    result = runner.invoke(app, [*args, "SELECT roster.scenario.absent FROM roster"])
    assert result.exit_code == 5
    hint = json.loads(result.output)["error"]["suggestion"]
    assert '"id"' in hint and "scenario.absent" not in hint


def test_count_by_uses_final_csv_cells_and_preserves_prior_exports(tmp_path):
    source = tmp_path / "input.ep"
    Results.example().git.save(source, sync_coop=False)
    target = tmp_path / "report.csv"
    runner = CliRunner()
    args = ["results", "sql", str(source), "-o", str(target), "--count-by", "ticket", "--preview-rows", "2"]

    def run_sql(statement):
        return runner.invoke(app, [*args, "--query", statement])

    result = run_sql("WITH vals(x) AS (VALUES ('07'),('007'),('07'),(NULL),(''),(2)) SELECT x AS ticket FROM vals")
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)["data"]
    with target.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    counts = Counter(r["ticket"] for r in rows)
    assert receipt["row_count"] == len(rows) == 6
    assert receipt["preview"] == {"rows": rows[:2], "truncated": True}
    assert receipt["count_by"] == {
        "header": "ticket", "distinct_values": 4, "truncated": False,
        "counts": [{"value": v, "rows": n} for v, n in counts.most_common()],
    }
    previous = target.read_bytes()
    assert run_sql("SELECT 1 AS other").exit_code == 2
    assert target.read_bytes() == previous
    empty = json.loads(run_sql("SELECT 1 AS ticket WHERE 0").output)["data"]
    assert empty["count_by"]["counts"] == [] and empty["row_count"] == 0
    many = run_sql(
        "WITH RECURSIVE seq(n) AS (VALUES(1) UNION ALL SELECT n+1 FROM seq WHERE n<30) "
        "SELECT n AS ticket FROM seq"
    )
    summary = json.loads(many.output)["data"]["count_by"]
    assert summary["truncated"] and summary["distinct_values"] == 30
    assert len(summary["counts"]) == 20
    assert runner.invoke(app, ["results", "sql", str(source), "--query", "SELECT 1", "--count-by", "ticket"]).exit_code == 2

    result = runner.invoke(app, ["results", "export", str(source), "--field", "answer.how_feeling", "feeling", "--limit", "2", "--output", str(target), "--count-by", "feeling"])
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)["data"]
    assert receipt["row_count"] == 2
    assert receipt["count_by"]["counts"] == [{"value": "OK", "rows": 1}, {"value": "Great", "rows": 1}]


def test_count_by_counts_exported_long_answers(tmp_path):
    source = tmp_path / "input.ep"
    Results.example().git.save(source, sync_coop=False)
    target = tmp_path / "answers.csv"
    result = CliRunner().invoke(app, [
        "results", "export", str(source), "--long", "--answered-only",
        "--field", "question_name", "question", "--field", "answer", "response",
        "--limit", "5", "--count-by", "question", "--output", str(target),
    ])
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)["data"]
    with target.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert receipt["row_count"] == len(rows) == 5
    counts = Counter(row["question"] for row in rows)
    assert receipt["count_by"]["counts"] == [
        {"value": value, "rows": count} for value, count in counts.most_common()
    ]

def test_join_overlapping_jsonl_events_and_empty_log(tmp_path):
    results = tmp_path / "responses.ep"
    Results.example().git.save(results, sync_coop=False)
    early, late = tmp_path / "early.jsonl", tmp_path / "late.ndjson"
    first = '{"id":"001","row":1,"payload":{"ms":33.5}}'
    early.write_text("\ufeff" + first + "\n\n")
    late.write_text(first + '\n{"id":"002","row":2,"is_preview":true}\n')
    query = """WITH logs AS (
        SELECT record FROM early UNION ALL SELECT record FROM late
    )
    SELECT s.rowid AS rider, COUNT(DISTINCT json_extract(record, '$.id')) AS opens,
           MAX(json_extract(record, '$.payload.ms')) AS ms
    FROM self AS s LEFT JOIN logs
      ON json_extract(record, '$.row') = s.rowid
     AND COALESCE(json_extract(record, '$.is_preview'), 0) = 0
    GROUP BY s.rowid ORDER BY rider"""
    command = ["results", "sql", str(results), "--table", "early", str(early),
               "--table", "late", str(late), "--query", query]
    runner = CliRunner()
    def rows():
        result = runner.invoke(app, command)
        assert result.exit_code == 0, result.output
        return json.loads(result.output)["data"]["rows"]
    output_rows = rows()
    assert output_rows[0] == {"rider": 1, "opens": 1, "ms": 33.5}
    assert all(row["opens"] == 0 and row["ms"] is None for row in output_rows[1:])
    bad = runner.invoke(app, [*command[:-1], "SELECT early.id FROM early"])
    assert bad.exit_code == 5
    assert "json_extract(table_alias.record, '$.id')" in json.loads(bad.output)["error"]["suggestion"]
    early.write_text("")
    late.write_text("\n")
    assert len(rows()) == 4
    assert all(row["opens"] == 0 for row in rows())

    output = tmp_path / "report.csv"
    output.write_text("previous report\n")
    for invalid in ["{broken", "[]", "null", "42", '{"id":NaN}']:
        late.write_text(first + "\n\n" + invalid + "\n")
        result = runner.invoke(app, [*command, "--output", str(output)])
        assert result.exit_code == 5, result.output
        assert "line 3" in json.loads(result.output)["error"]["message"]
        assert output.read_text() == "previous report\n"


def test_sql_joins_native_rosters_and_directories_without_losing_types(tmp_path):
    from edsl import Agent, AgentList, Scenario, ScenarioList

    base = tmp_path / "feedback.ep"
    panel = tmp_path / "panel.ep"
    lookup = tmp_path / "directory.ep"
    Results.example().git.save(base, sync_coop=False)
    AgentList(
        [
            Agent(name="007", traits={"site": "05", "weight": 0}),
            Agent(name="7", traits={"site": "5", "tags": ["new", "east"]}),
        ]
    ).git.save(panel, sync_coop=False)
    ScenarioList(
        [Scenario({"site": "5"}), Scenario({"site": "05", "label": "A"})]
    ).git.save(lookup, sync_coop=False)
    before = [p.read_bytes() for p in (panel, lookup)]
    runner = CliRunner()
    args = [
        "results",
        "sql",
        str(base),
        "--table",
        "drivers",
        str(panel),
        "--table",
        "sites",
        str(lookup),
    ]
    schema = runner.invoke(app, [*args, "--describe"])
    assert schema.exit_code == 0, schema.output
    tables = json.loads(schema.output)["data"]["tables"]
    assert set(tables) == {"self", "drivers", "sites"}
    assert tables["drivers"]["row_count"] == 2
    assert set(tables["drivers"]["columns"]) == {
        "name",
        "traits.site",
        "traits.weight",
        "traits.tags",
    }
    assert set(tables["sites"]["columns"]) == {"site", "label"}
    result = runner.invoke(
        app,
        [
            *args,
            "--query",
            """
        SELECT name, typeof([traits.weight]) AS kind, [traits.tags] AS tags, label
        FROM drivers JOIN sites ON [traits.site] = site ORDER BY drivers.rowid
    """,
        ],
    )
    assert result.exit_code == 0, result.output
    first, second = json.loads(result.output)["data"]["rows"]
    assert first == {"name": "007", "kind": "integer", "tags": None, "label": "A"}
    assert (
        second["name"] == "7" and second["kind"] == "null" and second["label"] is None
    )
    assert json.loads(second["tags"]) == ["new", "east"]
    assert [p.read_bytes() for p in (panel, lookup)] == before


def test_sql_named_json_and_empty_rosters(tmp_path):
    from edsl import AgentList, ScenarioList

    results = Results.example()
    target = tmp_path / "primary.ep"
    results.git.save(target, sync_coop=False)
    for filename, obj, columns in [
        ("panel.json", AgentList([]), {"name"}),
        ("empty.json", ScenarioList([], codebook={"badge": "Text ID"}), {"badge"}),
    ]:
        path = tmp_path / filename
        path.write_text(json.dumps(obj.to_dict(add_edsl_version=False)))
        flags = ["results", "sql", str(target), "--table", "roster", str(path)]
        r = CliRunner().invoke(app, [*flags, "--describe"])
        assert r.exit_code == 0, r.output
        table = json.loads(r.output)["data"]["tables"]["roster"]
        assert set(table["columns"]) == columns and table["row_count"] == 0
        assert (
            CliRunner()
            .invoke(app, [*flags, "--describe", "--query", "SELECT 1"])
            .exit_code
            == 2
        )

    legacy = tmp_path / "legacy.json"
    legacy.write_text(json.dumps(results.to_dict(add_edsl_version=False)))
    r = CliRunner().invoke(
        app,
        [
            "results",
            "sql",
            str(target),
            "--table",
            "other",
            str(legacy),
            "--query",
            "SELECT COUNT(*) AS n FROM other",
        ],
    )
    assert r.exit_code == 0, r.output
    assert json.loads(r.output)["data"]["rows"] == [{"n": len(results)}]


def test_named_inputs_run_an_unchanged_query_without_a_positional_file(tmp_path):
    from edsl import Scenario, ScenarioList

    directory = tmp_path / "directory.ep"
    weekly = tmp_path / "readings.csv"
    query = tmp_path / "approved.sql"
    out = tmp_path / "report.csv"
    ScenarioList([Scenario({"code": "02", "room": "West"})]).git.save(
        directory, sync_coop=False
    )
    weekly.write_text("code,n\n02,5\n")
    query.write_text("SELECT sites.room, self.n FROM sites JOIN self USING (code)")
    runner = CliRunner()
    base = ["results", "sql"]
    tables = ["--table", "self", str(weekly), "--table", "sites", str(directory)]
    run = runner.invoke(
        app, [*base, *tables, "--query-file", str(query), "-o", str(out)]
    )
    assert run.exit_code == 0, run.output
    assert out.read_text().splitlines() == ["room,n", "West,5"]

    other = runner.invoke(app, [*base, str(directory), "--describe"])
    assert other.exit_code == 0, other.output
    assert json.loads(other.output)["data"]["tables"]["self"]["row_count"] == 1

    args = ["--query", "SELECT * FROM absent"]
    bad = runner.invoke(app, [*base, *tables, *args])
    assert bad.exit_code == 5
    hint = json.loads(bad.output)["error"]["suggestion"]
    assert "'self'" in hint and "'sites'" in hint and "--table absent FILE" in hint
    assert "--as" not in hint
    bad = runner.invoke(app, [*base, str(directory), *args])
    assert "--as absent" in json.loads(bad.output)["error"]["suggestion"]

    original = weekly.read_bytes()
    for flags in [
        [],
        [*tables, "--as", "main"],
        [*tables, "--pair", "answer.n"],
        [*tables, "--column", "n"],
        [*tables, "--table", "SELF", str(weekly)],
        [*tables, "-o", str(weekly)],
    ]:
        bad = runner.invoke(app, [*base, *flags, "--query", "SELECT 1"])
        assert bad.exit_code == 2, bad.output
        assert json.loads(bad.output)["error"]["code"] == "USAGE_ERROR"
    assert weekly.read_bytes() == original



def test_documented_matrix_left_join_keeps_unrated_selections(tmp_path):
    from edsl import Agent, Model, QuestionCheckBox, QuestionMatrix, Scenario, Survey
    from edsl.results.result import Result

    survey = Survey([
        QuestionCheckBox(question_name="events", question_text="Which?", question_options=["Talk, Q&A", "Walk", "Lunch"]),
        QuestionMatrix(question_name="ratings", question_text="Rate each", question_items=["Talk, Q&A", "Walk", "Lunch"], question_options=[0, 1, 2]),
    ])
    answers = [
        (["Talk, Q&A", "Walk", "Lunch"], {"Walk": 2, "Talk, Q&A": 0}),
        (["Lunch", "Walk"], None),
        ([], {}),
    ]
    rows = [Result(agent=Agent(traits={"id": str(i).zfill(3)}), scenario=Scenario(), model=Model("test"),
                   iteration=0, survey=survey, answer={"events": events, "ratings": ratings})
            for i, (events, ratings) in enumerate(answers)]
    source, target = tmp_path / "responses.ep", tmp_path / "ratings.csv"
    Results(survey=survey, data=rows).git.save(source, sync_coop=False)
    query = """SELECT r.[agent.id] AS ID, event.value AS Event, score.value AS Rating
FROM self AS r
JOIN json_each(r.[answer.events]) AS event
LEFT JOIN json_each(r.[answer.ratings]) AS score ON score.key = event.value
ORDER BY r.[agent.id], event.key"""
    result = CliRunner().invoke(app, ["results", "sql", str(source), "--query", query, "--output", str(target)])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["row_count"] == 5
    with target.open(newline="") as stream:
        assert list(csv.reader(stream)) == [
            ["ID", "Event", "Rating"], ["000", "Talk, Q&A", "0"], ["000", "Walk", "2"],
            ["000", "Lunch", ""], ["001", "Lunch", ""], ["001", "Walk", ""],
        ]


def test_documented_comment_filter_excludes_ascii_whitespace():
    comments = [None, "", " ", chr(9), chr(10), chr(11), chr(12), chr(13),
                "".join(map(chr, [9, 10, 11, 12, 13, 32])), "0", "Helpful", "  yes  "]
    query = """SELECT COUNT(*) AS responses_with_comments
FROM self
WHERE trim([answer.comment], char(9,10,11,12,13,32)) <> ''"""
    data = Dataset([{"answer.comment": comments}])
    assert data.sql(query, remove_prefix=False).to_dicts() == [{"responses_with_comments": 3}]

def test_jsonl_inputs_work_with_named_tables_description_and_export_preview(tmp_path):
    from edsl import Agent, AgentList

    events = tmp_path / "events.ndjson"
    events.write_text('{"badge":"007","count":2}\n{"badge":"008","count":0}\n')
    roster = tmp_path / "roster.ep"
    AgentList([Agent(name="007"), Agent(name="008")]).git.save(roster, sync_coop=False)
    report = tmp_path / "counts.csv"
    original = events.read_bytes()
    runner = CliRunner()
    named = ["results", "sql", "--table", "events", str(events)]
    positional = ["results", "sql", str(events), "--as", "events"]
    for args in (named, positional):
        describe = runner.invoke(app, [*args, "--describe"])
        assert describe.exit_code == 0, describe.output
        assert json.loads(describe.output)["data"]["tables"] == {
            "events": {"columns": ["record"], "row_count": 2}
        }
        result = runner.invoke(app, [
            *args, "--table", "riders", str(roster), "--query",
            "SELECT riders.name AS badge, json_extract(events.record, '$.count') AS n "
            "FROM riders JOIN events ON riders.name = json_extract(events.record, '$.badge') "
            "ORDER BY riders.name",
            "--output", str(report), "--preview-rows", "1",
        ])
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        assert data["row_count"] == 2
        assert data["preview"] == {"rows": [{"badge": "007", "n": "2"}], "truncated": True}
        with report.open(newline="") as stream:
            assert list(csv.reader(stream)) == [["badge", "n"], ["007", "2"], ["008", "0"]]
        bad = runner.invoke(app, [*args, "--query", "SELECT events.badge FROM events"])
        assert bad.exit_code == 5, bad.output
        assert "json_extract(table_alias.record, '$.badge')" in json.loads(bad.output)["error"]["suggestion"]
    for option in ("--column", "--exposure"):
        invalid = runner.invoke(app, [*positional, option, "badge", "--query", "SELECT * FROM events"])
        assert invalid.exit_code == 5, invalid.output
        assert "Results file" in json.loads(invalid.output)["error"]["message"]
    assert events.read_bytes() == original


def test_standalone_sql_preview_preserves_types(tmp_path):
    src = tmp_path / "data.csv"
    src.write_text("name\nexample\n")
    runner = CliRunner()
    base = ["results", "sql", str(src)]
    args = [*base, "--query", "SELECT 1 AS n, NULL AS x UNION ALL SELECT 2, 'ok'"]
    rows = [{"n": 1, "x": None}, {"n": 2, "x": "ok"}]
    for size in (0, 1, 2, 3):
        result = runner.invoke(app, [*args, "--preview-rows", str(size)])
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["data"] == {
            "columns": ["n", "x"], "rows": rows[:size], "truncated": size < 2
        }
    for flags in ([*base, "--describe"], [*args, "--limit", "2"]):
        assert runner.invoke(app, [*flags, "--preview-rows", "1"]).exit_code == 2


def test_sql_column_hints_for_shell_and_scopes():
    from edsl.cli_commands.results_sql import _column_hint

    tables = {"self": ["agent.badge", "answer.days_late"]}
    assert "[agent.badge]" in _column_hint("agent.badge", tables)
    assert '"answer.days_late"' in _column_hint("answer.late_days", tables)
    assert "single quotes" in _column_hint("", tables)
    assert "rowid AS source_row" in _column_hint("ROWID", tables)


def test_all_rows_for_scripts_and_truncated_preview_warning(tmp_path):
    src = tmp_path / "data.csv"
    src.write_text("badge\n" + "".join(f"{i:03}\n" for i in range(28)))
    runner = CliRunner()
    base = ["results", "sql", str(src)]
    args = [*base, "--query", "SELECT badge, NULL AS x FROM self ORDER BY rowid"]

    def read(*options):
        result = runner.invoke(app, [*args, *options])
        assert result.exit_code == 0, result.output
        return json.loads(result.output)

    preview = read()
    assert len(preview["data"]["rows"]) == 20 and preview["data"]["truncated"]
    assert "--all-rows" in preview["warnings"][0]
    full = read("--all-rows")
    assert full["warnings"] == [] and not full["data"]["truncated"]
    assert full["data"]["rows"] == [{"badge": f"{i:03}", "x": None} for i in range(28)]
    assert full == read("--limit", "28")
    assert read("--preview-rows", "0")["warnings"]

    dest = tmp_path / "report.csv"
    for flags in (["--limit", "1"], ["--preview-rows", "0"], ["-o", str(dest)]):
        assert runner.invoke(app, [*args, "--all-rows", *flags]).exit_code == 2
    assert runner.invoke(app, [*base, "--describe", "--all-rows"]).exit_code == 2
    assert not dest.exists()
    receipt = read("-o", str(dest), "--preview-rows", "2")
    assert not receipt["warnings"] and receipt["data"]["row_count"] == 28
