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
