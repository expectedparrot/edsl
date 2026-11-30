import csv
import json

from click.testing import CliRunner

from edsl import Agent, Model, QuestionFreeText, Results, Scenario, Survey
from edsl.__main__ import app
from edsl.results.result import Result


def save_rows(tmp_path, specs):
    survey = Survey(
        [QuestionFreeText(question_name="q", question_text="What is your choice?")]
    )
    models = {"A": Model("test"), "B": Model("gpt-4o-mini", service_name="openai")}
    rows = [
        Result(
            agent=Agent(traits={"badge": badge}),
            scenario=Scenario({"arm": side}),
            model=models.get(side, models["B"]),
            iteration=attempt,
            answer={"q": value},
            survey=survey,
            prompt={},
            raw_model_response={},
        )
        for badge, side, attempt, value in specs
    ]
    path = tmp_path / "pilot.ep"
    Results(survey=survey, data=rows).git.save(path)
    return path


def invoke(path, args, code=0):
    result = CliRunner().invoke(app, ["results", "sql", str(path), *args])
    assert result.exit_code == code, result.output
    return json.loads(result.output)


def test_pair_coverage_csv_and_reversing_sides(tmp_path):
    path = save_rows(
        tmp_path,
        [
            ("07", "A", 0, "A"),
            ("07", "B", 0, "B"),
            ("007", "A", 0, None),
            ("007", "B", 0, "B"),
            ("7", "A", 0, "A"),
            ("07", "A", 1, ""),
            ("07", "B", 1, ""),
        ],
    )
    args = ["--pair", "answer.q", "--on", "agent.badge", "--on", "iteration.iteration"]
    preview = invoke(path, args)["data"]
    assert preview["pairing"] == {
        "left": "gpt-4o-mini",
        "right": "test",
        "total_pairs": 4,
        "complete_pairs": 2,
        "pairs_with_absent_row": 1,
        "pairs_with_both_rows_but_missing_answer": 1,
    }
    target = tmp_path / "disagreements.csv"
    outcome = invoke(
        path,
        args
        + [
            "--across",
            "scenario.arm",
            "--levels",
            "A",
            "B",
            "--query",
            "SELECT [agent.badge] AS badge,left_value,right_value FROM pairs WHERE left_value<>right_value",
            "-o",
            str(target),
        ],
    )["data"]
    assert outcome["pairing"]["left"] == "A" and outcome["row_count"] == 1
    with target.open(newline="") as f:
        assert list(csv.reader(f)) == [
            ["badge", "left_value", "right_value"],
            ["07", "A", "B"],
        ]
    # Omitting the iteration would silently collapse two different decisions.
    prior = target.read_bytes()
    err = invoke(path, args[:-2] + ["-o", str(target)], 5)["error"]
    assert err["details"]["agent.badge"] == "07" and err["details"]["left_rows"] == 2
    assert target.read_bytes() == prior


def test_pair_level_selection_and_errors(tmp_path):
    path = save_rows(
        tmp_path,
        [("001", "A", 0, "yes"), ("001", "B", 0, "yes"), ("001", "C's", 0, "no")],
    )
    args = ["--pair", "answer.q", "--on", "agent.badge", "--across", "scenario.arm"]
    assert invoke(path, args, 5)["error"]["details"]["available_levels"] == [
        "A",
        "B",
        "C's",
    ]
    assert (
        invoke(path, args + ["--levels", "A", "C's"])["data"]["rows"][0]["right_value"]
        == "no"
    )
    assert (
        invoke(path, args + ["--levels", "A", "absent"], 5)["error"]["code"]
        == "VALIDATION_ERROR"
    )
    assert invoke(path, args + ["--as", "pairs"], 2)["error"]["code"] == "USAGE_ERROR"
    assert (
        invoke(path, ["--on", "agent.badge", "--query", "SELECT 1"], 2)["error"]["code"]
        == "USAGE_ERROR"
    )
    assert invoke(path, ["--pair", "answer.q"], 2)["error"]["details"]["available"]
    assert (
        "not loaded"
        in invoke(path, ["--pair", "answer.q", "--on", "agent.missing"], 2)["error"][
            "message"
        ]
    )


def test_pair_rejects_missing_identifiers(tmp_path):
    path = save_rows(tmp_path, [(None, "A", 0, "yes"), ("001", "B", 0, "yes")])
    args = ["--pair", "answer.q", "--on", "agent.badge"]
    assert "missing a pairing key" in invoke(path, args, 5)["error"]["message"]
