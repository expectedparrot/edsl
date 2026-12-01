import csv
import json

from click.testing import CliRunner

from edsl import QuestionFreeText, Survey
from edsl.__main__ import app


def test_batch_renders_each_question_with_earlier_answers_and_reports_all_checks(
    tmp_path,
):
    survey = Survey(
        [
            QuestionFreeText(
                question_name="first", question_text="Visit {{ scenario.place }}."
            ),
            QuestionFreeText(
                question_name="closing", question_text="You said {{ first.answer }}."
            ),
        ]
    )
    path = tmp_path / "survey.ep"
    survey.git.save(path, sync_coop=False)
    original = path.read_bytes()
    report = tmp_path / "audit.csv"
    checks = [
        {
            "question": "first",
            "expect_text": ["North Hall"],
            "forbid_text": ["PRIOR_VALUE", "FUTURE_VALUE"],
        },
        {
            "question": "closing",
            "scope": "user",
            "expect_text": ["PRIOR_VALUE"],
            "forbid_text": ["FUTURE_VALUE"],
        },
        {"question": "closing", "scope": "system", "expect_text": ["PRIOR_VALUE"]},
    ]
    suite = {
        "cases": [
            {
                "name": "north",
                "answers": {"first": "PRIOR_VALUE", "closing": "FUTURE_VALUE"},
                "scenario": {"place": "North Hall"},
                "checks": checks,
            }
        ]
    }
    cmd = [
        "surveys",
        "check-prompts",
        str(path),
        "--cases",
        "-",
        "--output",
        str(report),
    ]
    result = CliRunner().invoke(app, cmd, input=json.dumps(suite))
    assert result.exit_code == 5, result.output
    rows = json.loads(result.output)["error"]["details"]
    assert [row["passed"] for row in rows] == [True, True, False]
    assert rows[-1]["missing_text"] == ["PRIOR_VALUE"]
    with report.open(newline="") as stream:
        assert [r["passed"] for r in csv.DictReader(stream)] == [
            "True",
            "True",
            "False",
        ]
    checks.pop()
    result = CliRunner().invoke(app, cmd, input=json.dumps(suite))
    assert (
        result.exit_code == 0 and len(json.loads(result.output)["data"]["checks"]) == 2
    )
    prior_report = report.read_bytes()
    for mistake in [
        {"question": "unknown", "expect_text": ["X"]},
        {"question": "closing", "expect_txt": ["X"]},
        {"question": "first", "expect_text": [""]},
        {"question": "first"},
    ]:
        suite["cases"][0]["checks"] = [mistake]
        result = CliRunner().invoke(app, cmd, input=json.dumps(suite))
        assert result.exit_code == 2 and json.loads(result.output)["status"] == "error"
        assert report.read_bytes() == prior_report
    assert path.read_bytes() == original


def test_reports_omitted_memory_and_piped_answers_without_failing_intentional_omissions(
    tmp_path,
):
    questions = [
        QuestionFreeText(question_name=name, question_text=text)
        for name, text in [
            ("badge", "Badge?"),
            ("opening", "First impression?"),
            ("closing", "In {{ scenario.city }}, you mentioned {{ opening.answer }}."),
        ]
    ]
    survey = Survey(questions)
    survey.add_targeted_memory("closing", "badge")
    source = tmp_path / "survey.ep"
    survey.git.save(source, sync_coop=False)
    case = {
        "name": "visitor",
        "scenario": {"city": "Berlin", "badge": "ALPHA"},
        "checks": [{"question": "closing", "expect_text": ["Berlin"]}],
    }
    cmd = ["surveys", "check-prompts", str(source), "--cases", "-"]

    def invoke():
        return CliRunner().invoke(app, cmd, input=json.dumps({"cases": [case]}))

    result = invoke()
    assert result.exit_code == 0
    assert "unprovided_prior_answers" in json.loads(result.output)["warnings"][0]
    check = json.loads(result.output)["data"]["checks"][0]
    assert check["unprovided_prior_answers"] == ["badge", "opening"]
    case["checks"][0]["expect_text"] = ["OAK-BENCH"]
    failure = json.loads(invoke().output)["error"]
    assert "unprovided_prior_answers" in failure["suggestion"]
    case["answers"] = {"badge": None, "opening": "OAK-BENCH"}
    assert (
        "unprovided_prior_answers"
        not in json.loads(invoke().output)["data"]["checks"][0]
    )


def test_csv_rows_expand_each_time_and_preserve_report_on_bad_inputs(tmp_path):
    survey = Survey(
        [
            QuestionFreeText(
                question_name="opening", question_text="Visit {{ scenario.place }}."
            )
        ]
    )
    path = tmp_path / "survey.ep"
    survey.git.save(path, sync_coop=False)
    template = {
        "cases": [
            {
                "name": {"$field": "ID"},
                "scenario": {"place": {"$field": "site name"}},
                "checks": [
                    {"question": "opening", "expect_text": [{"$field": "site name"}]}
                ],
            }
        ]
    }
    rows = tmp_path / "rows.csv"
    rows.write_text(
        '\ufeffID,site name\r\n008,"Quai, ouest"\r\n8,Annex\r\n', encoding="utf-8"
    )
    report = tmp_path / "audit.csv"
    args = [
        "surveys",
        "check-prompts",
        str(path),
        "--cases",
        "-",
        "--rows",
        str(rows),
        "-o",
        str(report),
    ]

    def invoke():
        return CliRunner().invoke(app, args, input=json.dumps(template))

    assert invoke().exit_code == 0
    with report.open(newline="") as f:
        assert [row["case"] for row in csv.DictReader(f)] == ["008", "8"]
    rows.write_text("ID,site name\n0009,Atrium\n")
    assert invoke().exit_code == 0
    selected = CliRunner().invoke(
        app,
        [
            *args,
            "--column",
            "case=visit_id",
            "--column",
            "question",
            "--column",
            "result",
        ],
        input=json.dumps(template),
    )
    assert selected.exit_code == 0
    with report.open(newline="") as stream:
        assert list(csv.reader(stream)) == [
            ["visit_id", "question", "result"],
            ["0009", "opening", "pass"],
        ]
    for bad in ["unknown", "question=", "question=visit_id"]:
        result = CliRunner().invoke(
            app,
            [*args, "--column", "case=visit_id", "--column", bad],
            input=json.dumps(template),
        )
        assert result.exit_code == 2
    original = report.read_bytes()
    assert b"0009" in original and b"008" not in original
    for bad in [
        "ID,name\n1,Annex\n",
        "ID,ID\n1,2\n",
        "ID,site name\n1\n",
        "ID,site name\n1,A\n1,B\n",
        "ID,site name\n",
    ]:
        rows.write_text(bad)
        result = invoke()
        assert result.exit_code == 2 and json.loads(result.output)["status"] == "error"
        assert report.read_bytes() == original
    rows.write_text("ID,site name\n9,A\n")
    args[-1] = str(rows)
    assert invoke().exit_code == 2 and rows.read_text().endswith("9,A\n")


def test_typed_row_references_are_preserved_and_never_expanded_as_templates(tmp_path):
    from edsl import Scenario, ScenarioList
    from edsl.cli_commands.prompt_case_rows import expand_prompt_cases

    one = {
        "id": "q01",
        "answers": ["A", "B"],
        "nested": {"$field": "not_a_reference"},
        "count": 0,
    }
    cases = {
        "cases": [
            {
                "name": {"$field": "id"},
                "answers": {
                    "first": {"$field": "answers"},
                    "second": {"$field": "nested"},
                },
                "scenario": {"n": {"$field": "count"}},
            }
        ]
    }
    raw = tmp_path / "rows.json"
    raw.write_text(json.dumps([one]))
    package = tmp_path / "rows.ep"
    ScenarioList([Scenario(one)]).git.save(package, sync_coop=False)
    for source in (raw, package):
        row = expand_prompt_cases(cases, source)["cases"][0]
        assert row == {
            "name": "q01",
            "answers": {"first": ["A", "B"], "second": {"$field": "not_a_reference"}},
            "scenario": {"n": 0},
        }
