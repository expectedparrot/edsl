import csv
import json

from click.testing import CliRunner

from edsl import QuestionFreeText, Survey
from edsl.__main__ import app


def test_batch_wording_check_and_failure_report(tmp_path):
    survey = Survey([
        QuestionFreeText(question_name="name", question_text="Name?"),
        QuestionFreeText(question_name="later", question_text="{{ name.answer or 'Guest' }}, ready?"),
    ])
    src = tmp_path / "survey.ep"
    survey.git.save(src, sync_coop=False)
    schema = tmp_path / "schema.json"
    schema.write_text("{}")
    cases, report = tmp_path / "copy.json", tmp_path / "reports" / "copy.csv"
    suite = {"cases": [
        {"name": "blank", "answers": {"name": ""}, "expected": {"later": "Guest, ready?"}},
        {"name": "named", "answers": {"name": "Jo"}, "expected": {"later": "Jo, ready!"}},
    ]}
    cases.write_text(json.dumps(suite))
    args = ["humanize", "schema", "validate", "--survey", str(src), "--schema", str(schema),
            "--wording-cases", str(cases)]
    runner = CliRunner()

    def run(code, *extra):
        result = runner.invoke(app, args + list(extra))
        assert result.exit_code == code, result.output
        return json.loads(result.stdout)

    err = run(5, "--wording-csv", str(report))["error"]
    assert err["code"] == "WORDING_MISMATCH"
    info, = err["details"]
    assert (info["checked"], info["mismatches"]) == (2, 1)
    direct = runner.invoke(app, ["surveys", "check-wording", str(src), "--schema", str(schema),
                                 "--cases", str(cases), "--output", str(report)])
    assert direct.exit_code == 5
    assert json.loads(direct.stdout)["error"] == err
    failure, = info["examples"]
    assert failure == {"case": "named", "question": "later", "expected": "Jo, ready!",
                       "actual": "Jo, ready?", "matches": False}
    with report.open(newline="") as f:
        rows = list(csv.DictReader(f))
    assert [(r["case"], r["actual"], r["matches"]) for r in rows] == [
        ("blank", "Guest, ready?", "True"), ("named", "Jo, ready?", "False")]
    suite["cases"][1]["expected"]["later"] = "Jo, ready?"
    cases.write_text(json.dumps(suite))
    assert run(0)["data"]["wording"] == {"cases": 2, "checked": 2, "mismatches": 0}

    for src_path in (src, schema, cases):
        original = src_path.read_bytes()
        run(2, "--wording-csv", str(src_path))
        assert src_path.read_bytes() == original
    run(2, "--answers", "{}")
    previous = report.read_bytes()
    for invalid in (
        [suite["cases"][0], suite["cases"][0]], [],
        [{"name": "test", "expected": {}}],
        [{"name": "test", "expected": {"unknown": ""}}],
        [{"name": "test", "expected": {"later": 1}}],
        [{"name": "test", "answers": {"wrong": ""}, "expected": {"later": "ok"}}],
    ):
        cases.write_text(json.dumps({"cases": invalid}))
        assert run(5, "--wording-csv", str(report))["error"]["code"] == "VALIDATION_ERROR"
        assert report.read_bytes() == previous


def test_check_wording_inline_and_without_schema(tmp_path):
    survey = Survey([
        QuestionFreeText(question_name="name", question_text="Name?"),
        QuestionFreeText(question_name="later", question_text="{{ name.answer }}, ready?"),
    ])
    source = tmp_path / "study.ep"
    survey.git.save(source, sync_coop=False)
    runner = CliRunner()
    def run(code, *args):
        result = runner.invoke(app, ["surveys", "check-wording", str(source), *args])
        assert result.exit_code == code, result.output
        return json.loads(result.stdout)

    checked = run(0, "--answers", '{"name":"Jo"}', "--expect", "later", "Jo, ready?")
    assert checked["data"]["wording"]["comparisons"][0]["actual"] == "Jo, ready?"
    failure = run(5, "--answers", '{"name":"Kim"}', "--expect", "later", "Jo, ready?")
    assert failure["error"]["details"][0]["examples"][0]["actual"] == "Kim, ready?"
    run(2, "--answers", "[]", "--expect", "later", "unused")
    run(2, "--expect", "later", "a", "--expect", "later", "b")
    cases = tmp_path / "examples.json"
    cases.write_text(json.dumps({"cases":[{"name":"one","answers":{"name":"Jo"},"expected":{"later":"Jo, ready?"}}]}))
    assert run(0, "--cases", str(cases))["data"]["wording"]["mismatches"] == 0
    run(2, "--cases", str(cases), "--expect", "later", "unused")
    original = source.read_bytes()
    run(2, "--expect", "name", "Name?", "-o", str(source))
    assert source.read_bytes() == original
