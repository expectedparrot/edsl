import csv
import io
import json

from click.testing import CliRunner

from edsl import Agent, Model, QuestionFreeText, Results, Scenario, Survey
from edsl.__main__ import app
from edsl.results.result import Result


def package(path, answers):
    survey = Survey([QuestionFreeText(question_name="note", question_text="Any note?")])
    rows = [
        Result(
            agent=Agent(),
            model=Model("test"),
            scenario=Scenario(
                {"ticket": "007", "choices": choices, "settings": settings}
            ),
            iteration=0,
            survey=survey,
            answer={"note": note},
        )
        for choices, settings, note in answers
    ]
    Results(survey=survey, data=rows).git.save(path, sync_coop=False)


def test_nested_cells_round_trip_through_csv_and_native_sql(tmp_path):
    source, dest = tmp_path / "pilot.ep", tmp_path / "handoff.csv"
    choices = ["Bread, rolls", "L'été", 'Say "hi"\nagain']
    settings = {"bring_guest": False, "detail": None, "days": [2, 4]}
    package(
        source, [(choices, settings, '["literal"]'), ([], {}, "null"), (None, None, "")]
    )
    columns = [
        "scenario.ticket",
        "scenario.choices",
        "scenario.settings",
        "answer.note",
    ]
    selection = [word for name in columns for word in ("--column", name)]
    runner = CliRunner()
    selected = runner.invoke(
        app, ["results", "select", str(source), *selection, "--csv"]
    )
    assert selected.exit_code == 0, selected.output
    names = ["Ticket", "Choices", "Settings", "Note"]
    fields = [
        word for col, name in zip(columns, names) for word in ("--field", col, name)
    ]
    saved = runner.invoke(
        app, ["results", "export", str(source), *fields, "--output", str(dest)]
    )
    assert saved.exit_code == 0, saved.output
    with dest.open(newline="") as stream:
        saved_header, *rows = list(csv.reader(stream))
    selected_header, *preview = csv.reader(io.StringIO(selected.stdout))
    assert selected_header == columns and saved_header == names and rows == preview
    assert [r[0] for r in rows] == ["007"] * 3
    assert [r[3] for r in rows] == ['["literal"]', "null", ""]
    assert json.loads(rows[0][1]) == choices and json.loads(rows[0][2]) == settings
    assert rows[1][1:3] == ["[]", "{}"] and rows[2][1:3] == ["", ""]
    query = "SELECT value AS choice FROM handoff, json_each(NULLIF(Choices,'')) ORDER BY handoff.rowid, key"
    replay = runner.invoke(
        app,
        [
            "results",
            "sql",
            str(source),
            "--table",
            "handoff",
            str(dest),
            "--query",
            query,
        ],
    )
    assert replay.exit_code == 0, replay.output
    assert [r["choice"] for r in json.loads(replay.output)["data"]["rows"]] == choices


def test_nonfinite_nested_value_does_not_replace_a_prior_csv(tmp_path):
    source = tmp_path / "pilot.ep"
    package(source, [([1], {}, "first"), ([float("nan")], {}, "second")])
    dest = tmp_path / "previous.csv"
    dest.write_text("previous complete report\n")
    for command in (
        ["results", "export", str(source), "--output", str(dest)],
        ["results", "select", str(source), "--csv"],
    ):
        failure = CliRunner().invoke(app, [*command, "--column", "scenario.choices"])
        assert failure.exit_code != 0
        message = json.loads(failure.output)["error"]["message"]
        assert "data row 2" in message and "scenario.choices" in message
    assert dest.read_text() == "previous complete report\n"


def test_export_keeps_interleaved_field_and_column_order(tmp_path):
    source, dest = tmp_path / "pilot.ep", tmp_path / "handoff.csv"
    package(source, [(["hello"], {}, "great, thanks")])
    args = ["results", "export", str(source), "-o", str(dest),
            "--column", "scenario.ticket", "--field", "answer.note", "Reply",
            "--column", "scenario.choices", "--field=scenario.settings", "Details",
            "--header", "scenario.ticket", "ID"]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    with dest.open(newline="") as stream:
        assert list(csv.reader(stream)) == [
            ["ID", "Reply", "scenario.choices", "Details"],
            ["007", "great, thanks", '["hello"]', "{}"],
        ]


def test_count_receipt_uses_the_json_cell_written_to_csv(tmp_path):
    source, dest = tmp_path / "pilot.ep", tmp_path / "choices.csv"
    package(source, [(["Tea"], {}, "one"), (["Tea"], {}, "two"), ([], {}, "three")])
    reply = CliRunner().invoke(app, [
        "results", "export", str(source), "--field", "scenario.choices", "Choices",
        "--output", str(dest), "--count-by", "Choices",
    ])
    assert reply.exit_code == 0, reply.output
    receipt = json.loads(reply.stdout)["data"]["count_by"]
    assert receipt["counts"] == [{"value": '["Tea"]', "rows": 2}, {"value": "[]", "rows": 1}]
    with dest.open(newline="") as stream:
        assert [row["Choices"] for row in csv.DictReader(stream)] == ['["Tea"]', '["Tea"]', '[]']
