import csv
import json

import pytest
from click.testing import CliRunner

from edsl import (
    Agent,
    Model,
    QuestionFreeText,
    QuestionNumerical,
    Results,
    Scenario,
    Survey,
)
from edsl.__main__ import app
from edsl.results.result import Result


@pytest.fixture
def saved(tmp_path):
    survey = Survey(
        [
            QuestionFreeText(question_name="note", question_text="Repair?"),
            QuestionNumerical(question_name="score", question_text="Rating?"),
        ]
    )
    records = [
        Result(
            agent=Agent(),
            model=Model("test"),
            scenario=Scenario({"ticket": ticket}),
            survey=survey,
            iteration=0,
            answer=answers,
        )
        for ticket, answers in [
            ("007", {"note": '  "Café,"\nnext  ', "score": 0}),
            ("7", {"note": " \t", "score": None}),
            ("09", {"score": 8}),
        ]
    ]
    path = tmp_path / "feedback.ep"
    Results(survey=survey, data=records).git.save(path, sync_coop=False)
    return path


def export(path, target, *opts):
    return CliRunner().invoke(
        app, ["results", "export", str(path), *opts, "-o", str(target)]
    )


def test_long_named_fields_and_types(saved, tmp_path):
    path = tmp_path / "coding.csv"
    receipt = export(
        saved,
        path,
        "--long",
        "--question-type",
        "free_text",
        "--answered-only",
        "--field",
        "scenario.ticket",
        "ticket",
        "--field",
        "question_name",
        "question",
        "--field",
        "answer",
        "response",
    )
    assert receipt.exit_code == 0, receipt.output
    assert json.loads(receipt.stdout)["data"]["row_count"] == 1
    with path.open(newline="") as stream:
        assert list(csv.reader(stream)) == [
            ["ticket", "question", "response"],
            ["007", "note", '  "Café,"\nnext  '],
        ]


def test_long_default_null_missing_and_zero(saved, tmp_path):
    path = tmp_path / "answers.json"
    receipt = export(saved, path, "--long")
    assert receipt.exit_code == 0, receipt.output
    rows = json.loads(path.read_text())
    assert all(
        list(row) == ["question_name", "question_type", "answer"] for row in rows
    )
    assert [r["answer"] for r in rows if r["question_type"] == "numerical"] == [
        0,
        None,
        8,
    ]
    assert len(rows) == 5
    receipt = export(
        saved,
        path,
        "--long",
        "--answered-only",
        "--question-type",
        "numerical",
        "--limit",
        "1",
    )
    assert receipt.exit_code == 0, receipt.output
    assert json.loads(path.read_text()) == [
        {"question_name": "score", "question_type": "numerical", "answer": 0}
    ]


def test_empty_selection_and_invalid_request_preserve_output(saved, tmp_path):
    path = tmp_path / "empty.csv"
    receipt = export(saved, path, "--long", "--question-type", "rank")
    assert receipt.exit_code == 0, receipt.output
    assert path.read_text().splitlines() == ["question_name,question_type,answer"]
    original = path.read_bytes()
    for flags in [
        ("--long", "--column", "bad"),
        ("--long", "--question-type", "free_txt"),
        ("--answered-only",),
    ]:
        assert export(saved, path, *flags).exit_code == 2
        assert path.read_bytes() == original


def test_sheet_by_unselected_question_field_at_answer_limit(saved, tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    path = tmp_path / "team.xlsx"
    receipt = export(
        saved,
        path,
        "--long",
        "--column",
        "scenario.ticket",
        "--column",
        "answer",
        "--sheet-by",
        "question_type",
        "--limit",
        "3",
    )
    assert receipt.exit_code == 0, receipt.output
    assert json.loads(receipt.stdout)["data"]["sheet_rows"] == {
        "free_text": 2,
        "numerical": 1,
    }
    book = openpyxl.load_workbook(path)
    assert list(book["numerical"].values)[1] == ("007", 0)


def test_saved_type_precedes_survey_and_older_rows_inherit_it(tmp_path):
    survey = Survey(
        [QuestionFreeText(question_name="item", question_text="What broke?")]
    )

    def record(answer, metadata):
        return Result(
            agent=Agent(),
            model=Model("test"),
            iteration=0,
            scenario=Scenario(),
            question_to_attributes=metadata,
            answer={"item": answer},
        )

    results = Results(
        survey=survey,
        data=[
            record(
                [],
                {
                    "item": {
                        "question_type": "checkbox",
                        "question_text": "Select parts.",
                    }
                },
            ),
            record("None", {}),
        ],
    )
    source = tmp_path / "older.json"
    source.write_text(json.dumps(results.to_dict()))
    path = tmp_path / "answers.jsonl"
    receipt = export(
        source,
        path,
        "--long",
        "--question-type",
        "free_text",
        "--question-type",
        "checkbox",
        "--answered-only",
    )
    assert receipt.exit_code == 0, receipt.output
    assert [json.loads(line) for line in path.read_text().splitlines()] == [
        {"question_name": "item", "question_type": "checkbox", "answer": []},
        {"question_name": "item", "question_type": "free_text", "answer": "None"},
    ]


def test_inspections_surface_recorded_type_disagreements_and_respect_question_filter(
    saved, tmp_path
):
    runner = CliRunner()
    source = Results.git.load(saved, sync_coop=False)
    data = source.to_dict()
    data["data"][0]["question_to_attributes"]["note"][
        "question_type"
    ] = "multiple_choice"
    path = tmp_path / "mixed.ep"
    Results.from_dict(data).git.save(path, sync_coop=False)
    for command in [["inspect"], ["surveys", "questions"], ["surveys", "show"]]:
        receipt = runner.invoke(app, [*command, str(path)])
        assert receipt.exit_code == 0, receipt.stdout
        (warning,) = [
            w
            for w in json.loads(receipt.stdout)["warnings"]
            if w["code"] == "RECORDED_QUESTION_TYPE_MISMATCH"
        ]
        assert warning["questions"] == {
            "note": {
                "survey_type": "free_text",
                "recorded_type_counts": {"multiple_choice": 1, "free_text": 1},
            }
        }
        assert "--question-type" in warning["suggestion"]
    receipt = runner.invoke(
        app, ["surveys", "questions", str(path), "--question", "score"]
    )
    assert receipt.exit_code == 0
    assert "RECORDED_QUESTION_TYPE_MISMATCH" not in receipt.stdout
