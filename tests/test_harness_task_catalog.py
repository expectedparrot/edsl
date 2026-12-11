"""Offline acceptance checks for the runnable benchmark tasks and request counters."""
import importlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


TRIALS = Path(__file__).resolve().parents[1] / "harnesses" / "trials"
EXAMPLES = {
    "author": [
        ["surveys", "create", "--question-type", "multiple_choice", "--question-name", "channel",
         "--question-text", "How did you hear about us?", "--option", "Friend", "--option", "Search",
         "--option", "Other", "--output", "intake.ep"],
        ["surveys", "add-question", "intake.ep", "--question-type", "free_text", "--question-name", "detail",
         "--question-text", "What stood out?"],
    ],
    "qsf": [
        ["surveys", "create", "--question-type", "multiple_choice", "--question-name", "participate",
         "--question-text", "Would you like to participate?", "--option", "Continue", "--option", "Decline",
         "--output", "intake.ep"],
        ["surveys", "add-question", "intake.ep", "--question-type", "free_text", "--question-name", "feedback",
         "--question-text", "What could we do better?"],
        ["surveys", "add-stop-rule", "intake.ep", "--question", "participate",
         "--expression", "{{ participate.answer }} == 'Decline'"],
    ],
    "human": [["surveys", "check-paths", "visit.ep", "--schema", "web.json", "--routes",
               '{"visitor":{"visit":"Yes"},"nonvisitor":{"visit":"No"}}', "--page-csv", "screens.csv"]],
    "build": [["jobs", "build", "--survey", "field.ep", "--agents", "panel.ep",
               "--scenarios", "sites.ep", "--output", "fieldwork.ep"]],
    "export": [["results", "export", "feedback.ep", "--column", "scenario.case_id",
                "--column", "answer.comment", "--output", "feedback.csv"]],
    "model": [["models", "create", "--model-spec", '{"model":"gpt-4o-mini","service":"openai"}',
               "--model-spec", '{"model":"claude-sonnet-4-5","service":"anthropic"}', "--output", "models.ep"]],
    "panel": [["agents", "create", "--from-csv", "roster.csv", "--name-field", "respondent_id", "--output", "panel.ep"]],
    "run": [["run", "demo.ep", "--local", "--n", "3", "--output", "rehearsal.ep"]],
    "scenario": [["scenarios", "create", "--from-csv", "sites.csv", "--output", "sites.ep"]],
}


@pytest.fixture(scope="module")
def trial_inputs(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.syspath_prepend(str(TRIALS))
        bench = importlib.import_module("benchmark")
        fixtures = tmp_path_factory.mktemp("fixtures")
        for suite in bench.SUITES.values():
            suite.make_fixtures(fixtures)
        yield bench, fixtures


@pytest.mark.parametrize("task", list(EXAMPLES))
def test_reference_artifact(task, trial_inputs, tmp_path):
    bench, fixtures = trial_inputs
    owners = {task: suite for suite in bench.SUITES.values() for task in suite.INPUTS}
    suite = owners[task]
    assert set(EXAMPLES) == set(owners) == {key for key, spec in bench.TASKS.items() if "prompt" in spec}
    for name in suite.INPUTS[task]:
        shutil.copyfile(fixtures / name, tmp_path / name)
    bench.wrapper(tmp_path)
    for args in EXAMPLES[task]:
        proc = subprocess.run(["./ep", *args], cwd=tmp_path, capture_output=True, text=True, check=True)
        assert json.loads(proc.stdout)["status"] == "ok"
    assert suite.correct(task, tmp_path, fixtures)
    if task == "qsf":
        # The same questions and choices with the stop rule removed must fail.
        subprocess.run(["./ep", "surveys", "create", *EXAMPLES[task][0][2:-2], "--output", "bad.ep"],
                       cwd=tmp_path, capture_output=True, check=True)
        subprocess.run(["./ep", "surveys", "add-question", "bad.ep", *EXAMPLES[task][1][3:]],
                       cwd=tmp_path, capture_output=True, check=True)
        (tmp_path / "bad.ep").replace(tmp_path / "intake.ep")
        assert suite.mismatch(task, tmp_path, fixtures) == "route.Decline.expected_end"
    if task == "human":
        screens = tmp_path / "screens.csv"
        screens.write_text(screens.read_text().replace("nonvisitor,2,thanks", "nonvisitor,2,feedback"))
        assert suite.mismatch(task, tmp_path, fixtures) == "screens.nonvisitor.page_2.items"
    if suite.INPUTS[task]:
        (tmp_path / suite.INPUTS[task][0]).write_bytes(b"replaced input")
        assert not suite.correct(task, tmp_path, fixtures)


def test_distinct_requests(tmp_path):
    labels = tmp_path / "requests.csv"
    labels.write_text("request_id,task\na,run\na,run\na,export\nb,other\n")
    output = subprocess.check_output([sys.executable, TRIALS / "catalog.py", "--requests", labels], text=True)
    assert "Distinct labeled user requests: 2" in output
    run = next(line for line in output.splitlines() if line.startswith("| run |"))
    assert run.split("|")[-3].strip() == "1"


def test_paired_regression(tmp_path):
    meta = {"suite": "same", "models": {"pi": "example"}, "tasks": ["export"], "planned": 2,
            "workers": 1, "repeats": 2}
    paths = []
    for i, passed in enumerate([True, False]):
        path = tmp_path / f"{i}.jsonl"
        row = dict(harness="pi", task="export", repetition=1, passed=passed, calls=2+i, seconds=3+i)
        path.write_text(json.dumps({"run": meta}) + "\n" + json.dumps(row) + "\n")
        paths.append(path)
    output = subprocess.check_output([sys.executable, TRIALS / "scorecard.py", "--compare", *paths], text=True)
    assert "| pi | export | 1 | 1 | 0 | +1 | +1.0 |" in output
