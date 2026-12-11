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
        bench.make_fixtures(fixtures)
        yield bench, fixtures


@pytest.mark.parametrize("task", list(EXAMPLES))
def test_reference_artifact(task, trial_inputs, tmp_path):
    bench, fixtures = trial_inputs
    assert set(EXAMPLES) == set(bench.INPUTS) == {key for key, spec in bench.TASKS.items() if "prompt" in spec}
    for name in bench.INPUTS[task]:
        shutil.copyfile(fixtures / name, tmp_path / name)
    bench.wrapper(tmp_path)
    for args in EXAMPLES[task]:
        proc = subprocess.run(["./ep", *args], cwd=tmp_path, capture_output=True, text=True, check=True)
        assert json.loads(proc.stdout)["status"] == "ok"
    assert bench.correct(task, tmp_path, fixtures)
    if bench.INPUTS[task]:
        (tmp_path / bench.INPUTS[task][0]).write_bytes(b"replaced input")
        assert not bench.correct(task, tmp_path, fixtures)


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
