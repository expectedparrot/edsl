import json

from click.testing import CliRunner

from edsl import Agent, Model, QuestionFreeText, Results, Scenario, Survey
from edsl.__main__ import app
from edsl.results import Result
from edsl.results.job_cost_calculator import JobCostCalculator


def sample():
    survey = Survey(
        [QuestionFreeText(question_name="trip", question_text="Your trip?")]
    )
    rows = []
    for index, (value, flag) in enumerate(
        [(0.12, True), (0.07, False), (0, False), (0.08, None), ("NA", False)]
    ):
        rows.append(
            Result(
                agent=Agent(name=f"R{index}"),
                scenario=Scenario(),
                model=Model("test"),
                iteration=index,
                survey=survey,
                answer={"trip": "bus"},
                raw_model_response={"trip_cost": value},
                cache_used_dict={} if flag is None else {"trip": flag},
            )
        )
    return Results(survey=survey, data=rows)


def test_reopened_package_and_jsonl_preserve_cache_evidence(tmp_path):
    results = sample()
    package = tmp_path / "results.ep"
    results.git.save(package, sync_coop=False)
    for loaded in (
        Results.git.load(package, sync_coop=False),
        Results.from_jsonl(results.to_jsonl()),
    ):
        assert [row["cache_used_dict"] for row in loaded] == [
            {"trip": True},
            {"trip": False},
            {"trip": False},
            {},
            {"trip": False},
        ]
        assert loaded.compute_job_cost() == results.compute_job_cost()
    original = results.to_jsonl().splitlines()
    # Same model-response data as an old package, without the optional cache field.
    for index, text in enumerate(original):
        record = json.loads(text)
        if "cache_used_dict" in record:
            record.pop("cache_used_dict")
            original[index] = json.dumps(record)
    legacy = Results.from_jsonl("\n".join(original))
    assert all(row["cache_used_dict"] == {} for row in legacy)
    assert (
        JobCostCalculator(legacy).recorded_cost_evidence()["by_cache_status"][
            "unknown"
        ]["priced"]
        == 4
    )


def test_cli_converts_and_reads_costs_from_actual_archive(tmp_path):
    results = sample()
    source = tmp_path / "source.json"
    source.write_text(json.dumps(results.to_dict(include_cache_info=True)))
    dest = tmp_path / "copy.ep"
    runner = CliRunner()
    saved = runner.invoke(app, ["inspect", str(source), "--save", str(dest)])
    assert saved.exit_code == 0, saved.output
    response = runner.invoke(app, ["results", "cost", str(dest), "--issue-limit", "1"])
    data = json.loads(response.output)
    assert response.exit_code == 0 and data["warnings"]
    report = data["data"]
    assert report["cost"] == results.compute_job_cost()
    assert report["by_cache_status"] == {
        "fresh": {"recorded_usd": 0.07, "priced": 2, "unpriced": 1},
        "cached": {"recorded_usd": 0.12, "priced": 1, "unpriced": 0},
        "unknown": {"recorded_usd": 0.08, "priced": 1, "unpriced": 0},
    }
    assert report["issue_count"] == 2
    assert report["issues"] == [
        {
            "result_index": 3,
            "agent_name": "R3",
            "iteration": 3,
            "question": "trip",
            "cache_status": "unknown",
            "recorded_usd": 0.08,
        }
    ]


def test_only_recorded_response_metadata_contributes_to_costs():
    rows = [
        dict(answer={"derived": 10}),
        dict(
            answer={"skipped": None, "derived": 10},
            raw_model_response={
                "one_raw_model_response": {},
                "two_cost": True,
                "three_cost": float("nan"),
                "four_cost": -1,
            },
            cache_used_dict={"one": "false", "two": False, "three": True},
        ),
    ]
    data = JobCostCalculator(rows).recorded_cost_evidence(0)
    assert data["rows_without_evidence"] == 1
    assert data["issue_count"] == 4 and data["issues"] == []
    assert [
        data["by_cache_status"][k]["unpriced"] for k in ("fresh", "cached", "unknown")
    ] == [1, 1, 2]


def test_unsent_tasks_do_not_hide_a_genuinely_missing_response_price():
    raw = {
        "a_response_metadata": {"task_status": "skipped", "provider_calls_attempted": 0},
        "b_response_metadata": {"task_status": "blocked", "provider_calls_attempted": 0},
        "c_response_metadata": {"task_status": "skipped", "provider_calls_attempted": 1},
        "d_response_metadata": {"task_status": "completed", "provider_calls_attempted": 0},
        "e_response_metadata": {"task_status": "skipped", "provider_calls_attempted": 0},
        "e_cost": 1.25,
    }
    report = JobCostCalculator([dict(raw_model_response=raw, cache_used_dict={"d": True, "e": False})]).recorded_cost_evidence(1)
    assert report["issue_count"] == 2 and report["issues"][0]["question"] == "c"
    assert report["by_cache_status"]["unknown"]["unpriced"] == 1
    assert report["by_cache_status"]["cached"]["unpriced"] == 1
    assert report["by_cache_status"]["fresh"]["recorded_usd"] == 1.25
    skipped = JobCostCalculator([dict(raw_model_response={"a_response_metadata": raw["a_response_metadata"]})]).recorded_cost_evidence()
    assert skipped["issue_count"] == 0 and skipped["rows_without_evidence"] == 0


def test_question_cost_export_crosses_prices_with_cache_flags(tmp_path):
    import csv

    results = sample()
    results.survey = Survey([*results.survey.questions,
                             QuestionFreeText(question_name="unused", question_text="Anything else?")])
    path = tmp_path / "pilot.ep"
    results.git.save(path, sync_coop=False)
    output_path = tmp_path / "question-costs.csv"
    cli = CliRunner()
    args = ["results", "cost", str(path)]
    report = cli.invoke(app, [*args, "--by-question", "--issue-limit", "0"])
    assert report.exit_code == 0, report.output
    data = json.loads(report.output)["data"]
    assert list(data["by_question"]) == ["trip", "unused"]
    assert data["by_question"]["trip"] == data["by_cache_status"]
    assert data["issue_count"] == 2 and data["issues"] == []
    assert all(bucket == {"priced": 0, "unpriced": 0, "recorded_usd": 0}
               for bucket in data["by_question"]["unused"].values())
    written = cli.invoke(app, [*args, "-o", str(output_path),
                               "--report-column", "question", "Question",
                               "--report-column", "fresh_unpriced", "Missing new price"])
    assert written.exit_code == 0, written.output
    saved = json.loads(written.output)["data"]
    assert saved["saved"]["row_count"] == 2 and "by_question" not in saved
    with output_path.open(newline="") as f:
        assert list(csv.reader(f)) == [["Question", "Missing new price"], ["trip", "1"], ["unused", "0"]]
    original = output_path.read_bytes()
    bad = cli.invoke(app, [*args, "-o", str(output_path), "--report-column", "bad", "Bad"])
    assert bad.exit_code == 2 and output_path.read_bytes() == original
    assert "by_question" not in json.loads(cli.invoke(app, args).output)["data"]


def test_question_costs_for_legacy_rows_without_a_survey():
    rows = [{"raw_model_response": {"q_cost": 2, "human_raw_model_response": "Not Applicable", "never_response_metadata": {
        "task_status": "blocked", "provider_calls_attempted": 0}},
        "answer": {"derived": 1}, "cache_used_dict": {}}]
    grouped = JobCostCalculator(rows).recorded_cost_evidence(by_question=True)["by_question"]
    assert grouped["q"]["unknown"] == {"recorded_usd": 2, "priced": 1, "unpriced": 0}
    assert "derived" not in grouped
    assert all(not bucket["priced"] and not bucket["unpriced"]
               for q in ("never", "human") for bucket in grouped[q].values())


def test_question_cost_csv_keeps_small_prices_without_float_artifacts(tmp_path):
    from edsl.cli_commands.results import _write_question_costs

    dest = tmp_path / "costs.csv"
    report = {"a": {"fresh": {"recorded_usd": .07 + .05}}, "b": {"fresh": {"recorded_usd": 1e-14}}}
    _write_question_costs(dest, report, [("question", "Question"), ("fresh_recorded_usd", "New USD")])
    assert dest.read_text().splitlines() == ["Question,New USD", "a,0.12", "b,1e-14"]
