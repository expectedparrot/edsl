"""Offline acceptance checks for the runnable benchmark tasks and request counters."""
import csv
import importlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


TRIALS = Path(__file__).resolve().parents[1] / "harnesses" / "trials"
EXAMPLES = {
    "human-labels": [
        ["results", "sql", "predictions.ep", "--as", "p", "--table", "h", "human_labels.csv",
         "--query", """SELECT COALESCE(p.[scenario.record_id], h.record_id) AS record_id,
             p.[answer.category] AS prediction, h.human_label,
             CASE WHEN h.record_id IS NULL THEN 'prediction_only'
                  WHEN p.[scenario.record_id] IS NULL THEN 'review_only'
                  WHEN p.[answer.category] = h.human_label THEN 'agree' ELSE 'disagree' END AS status
             FROM p FULL OUTER JOIN h ON p.[scenario.record_id] = h.record_id""", "-o", "agreement.csv"],
    ],
    "batch-resume": [["run-manifest", "batch.json"]],
    "assigned-notice-renamed": [
        ["agents", "create", "--from-csv", "panel.csv", "-o", "people.ep"],
        ["scenarios", "create", "--from-csv", "delivery.csv", "-o", "notices.ep"],
        ["surveys", "create", "--question-type", "linear_scale", "--question-name", "rating",
         "--question-text", "Rate this notice: {{ scenario.notice_text }}",
         "--option-json", "1", "--option-json", "2", "--option-json", "3", "--option-json", "4",
         "--option-json", "5", "-o", "clarity.ep"],
        ["jobs", "build", "--survey", "clarity.ep", "--agents", "people.ep", "--scenarios", "notices.ep",
         "--models", "test-model.ep", "--match-agents-scenarios", "panel_code", "recipient_code", "-o", "assigned.ep"],
        ["run", "assigned.ep", "--local", "-o", "ratings.ep"],
        ["results", "export", "ratings.ep", "--field", "agent.panel_code", "panel_code",
         "--field", "scenario.notice_code", "notice_code", "--field", "answer.rating", "rating", "-o", "ratings.csv"],
    ],
    "assigned-notice": [
        ["agents", "create", "--from-csv", "roster.csv", "-o", "people.ep"],
        ["scenarios", "create", "--from-csv", "assignments.csv", "-o", "notices.ep"],
        ["surveys", "create", "--question-type", "linear_scale", "--question-name", "rating",
         "--question-text", "Rate the clarity of this notice: {{ scenario.message }}",
         "--option-json", "1", "--option-json", "2", "--option-json", "3", "--option-json", "4",
         "--option-json", "5", "-o", "clarity.ep"],
        ["jobs", "build", "--survey", "clarity.ep", "--agents", "people.ep", "--scenarios", "notices.ep",
         "--models", "test-model.ep", "--match-agents-scenarios", "respondent_id", "respondent_id",
         "--expect-interviews", "6", "-o", "assigned.ep"],
        ["run", "assigned.ep", "--local", "-o", "ratings.ep"],
        ["results", "export", "ratings.ep", "--field", "agent.respondent_id", "respondent_id",
         "--field", "scenario.message_id", "message_id", "--field", "answer.rating", "rating", "-o", "ratings.csv"],
    ],
    "export-handoff": [["results", "export", "feedback.ep", "--field", "scenario.case_id", "ticket",
                        "--column", "agent.region", "--column", "answer.comment", "--header", "answer.comment", "reply",
                        "-o", "handoff.csv"]],
    "message-study": [
        ["agents", "create", "--from-csv", "roster.csv", "--name-field", "respondent_id", "-o", "people.ep"],
        ["scenarios", "create", "--from-csv", "messages.csv", "-o", "notices.ep"],
        ["surveys", "create", "--question-type", "linear_scale", "--question-name", "rating",
         "--question-text", "Rate the clarity of this notice: {{ scenario.message }}",
         "--option-json", "1", "--option-json", "2", "--option-json", "3", "--option-json", "4",
         "--option-json", "5", "--output", "clarity.ep"],
        ["run", "--survey", "clarity.ep", "--agents", "people.ep", "--scenarios", "notices.ep",
         "--models", "test-model.ep", "--local", "--output", "ratings.ep"],
        ["results", "export", "ratings.ep", "--field", "agent.agent_name", "respondent_id",
         "--field", "scenario.message_id", "message_id", "--field", "answer.rating", "rating", "-o", "ratings.csv"],
    ],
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
            directory = fixtures / suite.__name__
            directory.mkdir()
            suite.make_fixtures(directory)
        yield bench, fixtures


@pytest.mark.parametrize("task", list(EXAMPLES))
def test_reference_artifact(task, trial_inputs, tmp_path):
    bench, fixtures = trial_inputs
    owners = {task: suite for suite in bench.SUITES.values() for task in suite.INPUTS}
    suite = owners[task]
    fixtures = fixtures / suite.__name__
    assert set(EXAMPLES) == set(owners) == {key for key, spec in bench.TASKS.items() if "prompt" in spec}
    for name in suite.INPUTS[task]:
        shutil.copyfile(fixtures / name, tmp_path / name)
    bench.wrapper(tmp_path)
    for args in EXAMPLES[task]:
        proc = subprocess.run(["./ep", *args], cwd=tmp_path, capture_output=True, text=True)
        if task == "batch-resume":
            assert proc.returncode == 6, proc.stdout
            (tmp_path / "batch-check.json").write_text(proc.stdout)
        else:
            assert proc.returncode == 0, proc.stdout
            assert json.loads(proc.stdout)["status"] == "ok"
    assert suite.correct(task, tmp_path, fixtures)
    if task == "batch-resume":
        calls = [json.loads(line) for line in (tmp_path / "commands.jsonl").read_text().splitlines()]
        check, = calls
        assert suite.expected_batch_response(check, tmp_path)
        assert not suite.expected_batch_response({**check, "argv": [*check["argv"], "--execute"]}, tmp_path)
        assert not suite.expected_batch_response({**check, "error": {"code": "INCOMPLETE_RUNS"}}, tmp_path)
        assert suite.mismatch(task, tmp_path, fixtures, calls=[]) == "batch.unverified_receipt"
    if task == "human-labels":
        path = tmp_path / "agreement.csv"
        original = path.read_bytes()
        with path.open(newline="") as stream:
            header, *rows = csv.reader(stream)
        with path.open("w", newline="") as stream:
            csv.writer(stream).writerows([header, *(row for row in rows if row[-1] in {"agree", "disagree"})])
        assert suite.mismatch(task, tmp_path, fixtures) == "agreement.rows"
        path.write_bytes(original)
    if task == "message-study":
        check_study_corruptions(suite, task, tmp_path, fixtures)
    if task == "assigned-notice":
        check_assigned_notice(suite, task, tmp_path, fixtures)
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


def check_assigned_notice(suite, task, work, fixtures):
    from edsl import Prompt, Results

    path = work / "ratings.ep"
    csv_path = work / "ratings.csv"
    original_csv = csv_path.read_bytes()
    with csv_path.open(newline="") as stream:
        header, *rows = csv.reader(stream)
    with csv_path.open("w", newline="") as stream:
        csv.writer(stream).writerows([header, *reversed(rows)])
    assert suite.correct(task, work, fixtures)
    with csv_path.open("a", newline="") as stream:
        csv.writer(stream).writerow(rows[0])
    assert suite.mismatch(task, work, fixtures) == "csv.rows"
    csv_path.write_bytes(original_csv)

    original = path.read_bytes()
    path.write_text("respondent_id,message_id,rating\nR01,desk,4\n")
    assert suite.mismatch(task, work, fixtures) == "results.load.invalid_archive"
    path.write_bytes(original)
    csv_path.write_bytes(b"\xff\xff")
    assert suite.mismatch(task, work, fixtures) == "csv.read.UnicodeDecodeError"
    csv_path.write_bytes(original_csv)

    results = Results.load(str(path))
    results[0].scenario["respondent_id"] = next(p for p in suite.PEOPLE if p != results[0].agent.traits["respondent_id"])
    results.git.save(path, sync_coop=False, allow_new_commit=True)
    assert suite.mismatch(task, work, fixtures) == "results.respondent_id.conflict"
    path.write_bytes(original)
    results = Results.load(str(path))
    results[0]["prompt"]["rating_user_prompt"] = Prompt(" ".join(suite.NOTICES.values()))
    results.git.save(path, sync_coop=False, allow_new_commit=True)
    assert suite.mismatch(task, work, fixtures) == "results.presented_notice"
    path.write_bytes(original)

    # Six unique people, consistent CSV and saved prompts, but every person
    # received the notice on the same physical row of the other file.
    results = Results.load(str(path))
    positional = dict(zip(suite.PEOPLE, suite.ASSIGNMENTS.values()))
    assert all(positional[p] != suite.ASSIGNMENTS[p] for p in suite.PEOPLE)
    with csv_path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        for row in results:
            person = row.agent.traits["respondent_id"]
            notice = positional[person]
            row.scenario["message_id"] = notice
            row.scenario["message"] = suite.NOTICES[notice]
            row["prompt"]["rating_user_prompt"] = Prompt(suite.NOTICES[notice])
            writer.writerow([person, notice, row.answer["rating"]])
    results.git.save(path, sync_coop=False, allow_new_commit=True)
    assert suite.mismatch(task, work, fixtures) == "results.assignment"
    path.write_bytes(original)
    csv_path.write_bytes(original_csv)


def check_study_corruptions(suite, task, work, fixtures):
    from edsl import Results

    csv_path = work / "ratings.csv"
    with csv_path.open(newline="") as stream:
        header, *rows = csv.reader(stream)
    for data, issue in [
        (list(reversed(rows)), ""),
        (rows[:-1], "csv.missing_pair"),
        ([*rows[:-1], rows[0]], "csv.duplicate_pair"),
        ([rows[0][:2] + ["1" if rows[0][2] != "1" else "5"], *rows[1:]], "csv.rating_mismatch"),
    ]:
        with csv_path.open("w", newline="") as stream:
            csv.writer(stream).writerows([header, *data])
        assert suite.mismatch(task, work, fixtures) == issue
    with csv_path.open("w", newline="") as stream:
        csv.writer(stream).writerows([header, *rows])
    path = work / "ratings.ep"
    original = path.read_bytes()
    results = Results.load(str(path))
    rows = list(results)
    for data, issue in [(rows[:-1], "results.missing_pair"), ([*rows[:-1], rows[0]], "results.duplicate_pair")]:
        Results(survey=results.survey, data=data).git.save(path, sync_coop=False, allow_new_commit=True)
        assert suite.mismatch(task, work, fixtures) == issue
    first = rows[0]
    other = next(r for r in rows if r.scenario["message_id"] != first.scenario["message_id"])
    first["prompt"]["rating_user_prompt"] = other["prompt"]["rating_user_prompt"]
    results.git.save(path, sync_coop=False, allow_new_commit=True)
    assert suite.mismatch(task, work, fixtures) == "results.presented_message"
    path.write_bytes(original)
    assert suite.correct(task, work, fixtures)


def test_distinct_requests(tmp_path):
    labels = tmp_path / "requests.csv"
    labels.write_text("request_id,task\na,run\na,run\na,export\nb,other\n")
    output = subprocess.check_output([sys.executable, TRIALS / "catalog.py", "--requests", labels], text=True)
    assert "Distinct labeled user requests: 2" in output
    run = next(line for line in output.splitlines() if line.startswith("| run |"))
    assert run.split("|")[-3].strip() == "1"


def test_keep_failed_outputs_copies_only_requested_regular_files(trial_inputs, tmp_path):
    bench, _ = trial_inputs
    work = tmp_path / "trial"
    work.mkdir()
    (work / "ratings.ep").write_bytes(b"bad package")
    (work / "commands.jsonl").write_text("command log")
    (work / "ratings.csv").symlink_to(work / "commands.jsonl")
    destination = tmp_path / "failed" / "pi" / "assigned-notice" / "2"
    names = bench.keep_failed_outputs(work, destination, ["ratings.ep", "ratings.csv", "missing.ep"])
    assert names == ["ratings.ep"]
    assert list(destination.iterdir()) == [destination / "ratings.ep"]
    assert (destination / "ratings.ep").read_bytes() == b"bad package"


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


def test_failure_records_keep_command_and_code_together(trial_inputs):
    bench, _ = trial_inputs
    calls = [
        {"argv": ["ep", "results", "export", "private-input.ep"], "exit_code": 0},
        {"argv": ["ep", "run", "--json", "private-value"], "exit_code": 2, "error": {"code": "INVALID_JSON"}},
        {"argv": ["ep", "unknown-input"], "exit_code": 1},
    ]
    assert bench.failed_commands(calls) == [
        {"command": "run", "code": "INVALID_JSON"}, {"command": "ep", "code": "NONZERO_EXIT"},
    ]
