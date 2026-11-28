import json

from click.testing import CliRunner

from edsl import QuestionBudget, QuestionDemand, Survey
from edsl.__main__ import app


def test_mixed_batch_returns_every_actual_observation_and_preserves_source(tmp_path):
    study = Survey([QuestionBudget.example(), QuestionDemand.example()])
    source = tmp_path / "survey.ep"
    study.git.save(source, sync_coop=False)
    original = source.read_bytes()
    budget, demand = study.question_names
    cases = [
        {
            "case_id": "balanced",
            "question": budget,
            "answer": [0, 25, 25, 50],
            "expected": "accept",
        },
        {"question": budget, "answer": [0, 25, 25, 49], "expected": "reject"},
        {"question": demand, "answer": [0, 1, 2, 3], "expected": "reject"},
        {"question": demand, "answer": [1, 0, -1, 0]},
    ]
    runner = CliRunner()
    args = ["surveys", "check-answers", str(source)]
    result = runner.invoke(app, [*args, "--cases", "-"], input=json.dumps(cases))
    assert result.exit_code == 5, result.output
    checks = json.loads(result.output)["error"]["details"]
    assert [c["observed"] for c in checks] == ["accept", "reject", "accept", "reject"]
    assert checks[0]["case_id"] == "balanced" and checks[0]["normalized_answer"] == [
        0,
        25,
        25,
        50,
    ]
    assert checks[1]["passed"] and checks[1]["reason"] and checks[2]["passed"] is False
    assert "passed" not in checks[3]
    result = runner.invoke(
        app, [*args, "--case", json.dumps(cases[0]), "--case", json.dumps(cases[1])]
    )
    assert (
        result.exit_code == 0 and len(json.loads(result.output)["data"]["checks"]) == 2
    )
    for values in (
        [dict(cases[0], question="missing")],
        [cases[0], cases[0]],
        [dict(cases[0], expected=None)],
        [dict(cases[0], anser=0)],
        [],
    ):
        result = runner.invoke(app, [*args, "--cases", "-"], input=json.dumps(values))
        assert result.exit_code == 2 and json.loads(result.output)["status"] == "error"
    assert source.read_bytes() == original


def test_export_mismatches_but_keep_report_on_invalid_input(tmp_path):
    import csv

    source = tmp_path / "survey.ep"
    q = QuestionBudget.example()
    Survey([q]).git.save(source, sync_coop=False)
    report = tmp_path / "audit.csv"
    cases = tmp_path / "input.csv"
    case = {
        "case_id": "subtotal, low",
        "question": q.name,
        "answer": [0, 10, 10, 10],
        "expected": "accept",
    }
    cases.write_text(json.dumps([case]))
    args = [
        "surveys",
        "check-answers",
        str(source),
        "--cases",
        str(cases),
        "--column",
        "case_id",
        "--column",
        "observed",
    ]
    result = CliRunner().invoke(app, [*args, "-o", str(report)])
    assert (
        result.exit_code == 5
        and json.loads(result.output)["error"]["details"][0]["passed"] is False
    )
    with report.open(newline="") as f:
        assert list(csv.reader(f)) == [
            ["case_id", "observed"],
            ["subtotal, low", "reject"],
        ]
    original = report.read_bytes()
    result = CliRunner().invoke(app, [*args, "-o", str(cases)])
    assert result.exit_code == 2 and json.loads(cases.read_text()) == [case]
    cases.write_text("[]")
    assert CliRunner().invoke(app, [*args, "-o", str(report)]).exit_code == 2
    assert report.read_bytes() == original
