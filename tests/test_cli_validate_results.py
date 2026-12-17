"""Saved Results must be validated as Results without executing a job."""
import gzip
import json

import pytest
from click.testing import CliRunner

from edsl import Agent, Model, QuestionFreeText, Results, Scenario, Survey
from edsl.__main__ import app
from edsl.results import Result


@pytest.fixture
def results():
    survey = Survey([QuestionFreeText(question_name="comment", question_text="Feedback?")])
    row = Result(agent=Agent(), scenario=Scenario(), model=Model("test"),
                 iteration=0, answer={"comment": "Useful"}, survey=survey)
    return Results(survey=survey, data=[row])


@pytest.mark.parametrize("format", ["ep", "json", "json.gz", "stdin", "inline", "untagged"])
def test_validate_results_formats(results, tmp_path, format):
    raw = results.to_dict()
    if format == "untagged":
        raw.pop("edsl_class_name", None)
    payload = json.dumps(raw)
    stdin = None
    if format in {"inline", "untagged"}:
        args = ["--json", payload]
    elif format == "stdin":
        args, stdin = [], payload
    else:
        path = tmp_path / f"results.{format}"
        if format == "ep":
            results.git.save(path, sync_coop=False)
        elif format == "json.gz":
            path.write_bytes(gzip.compress(payload.encode()))
        else:
            path.write_text(payload)
        before = path.read_bytes()
        args = ["--file", str(path)]
    run = CliRunner().invoke(app, ["validate", *args], input=stdin)
    assert run.exit_code == 0, run.output
    data = json.loads(run.output)["data"]
    assert data == {"valid": True, "object_type": "results",
                    "validation_scope": "deserialization", "result_count": 1,
                    "question_names": ["comment"]}
    assert "Useful" not in run.output  # compact receipt, no response dump
    if format in {"ep", "json", "json.gz"}:
        assert path.read_bytes() == before


def test_empty_results_are_valid(results):
    raw = results.to_dict()
    raw["data"] = []
    run = CliRunner().invoke(app, ["validate", "--type", "results", "--json", json.dumps(raw)])
    assert run.exit_code == 0, run.output
    assert json.loads(run.output)["data"]["result_count"] == 0


@pytest.mark.parametrize("bad_data", [None, {}, [None], [{}]])
def test_malformed_results_are_validation_errors(results, bad_data):
    raw = results.to_dict()
    raw["data"] = bad_data
    run = CliRunner().invoke(app, ["validate", "--json", json.dumps(raw)])
    assert run.exit_code == 5, run.output
    assert json.loads(run.output)["error"]["code"] == "VALIDATION_ERROR"


def test_forced_results_rejects_jobs(results):
    run = CliRunner().invoke(app, ["validate", "--type", "results", "--json",
                                  json.dumps(results.survey.to_jobs().to_dict())])
    assert run.exit_code == 5, run.output
    assert "Expected Results, found Jobs" in json.loads(run.output)["error"]["message"]


def test_non_object_is_validation_error():
    run = CliRunner().invoke(app, ["validate", "--json", "[]"])
    assert run.exit_code == 5, run.output
    assert json.loads(run.output)["error"]["code"] == "VALIDATION_ERROR"
