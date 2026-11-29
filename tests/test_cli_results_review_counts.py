import json

from click.testing import CliRunner

from edsl import Results
from edsl.__main__ import app


def saved(tmp_path, records):
    data = Results.example().to_dict()
    base, *_ = data["data"]
    data["data"] = [
        {**base, "answer": answers, "scenario": {"district": district}}
        for district, answers in records
    ]
    path = tmp_path / "ballot.ep"
    Results.from_dict(data).git.save(path, sync_coop=False)
    return path


def review_file(path, *options):
    response = CliRunner().invoke(app, ["results", "review", str(path), *options])
    assert response.exit_code == 0, response.output
    return json.loads(response.output)["data"]


def test_display_width_never_changes_frequencies_or_group_sizes(tmp_path):
    prefix = "Terms of the original agreement. " * 10
    a, b = prefix + "Refund", prefix + "Credit"
    rows = [
        (a, {"vote": b, "score": None}),
        (a, {"vote": b, "score": 0}),
        (b, {"vote": a, "score": None}),
    ]
    opts = [
        "--column",
        "answer.vote",
        "--column",
        "answer.score",
        "--group-by",
        "scenario.district",
    ]
    path = saved(tmp_path, rows)
    compact = review_file(path, *opts, "--text-chars", "40")
    full = review_file(path, *opts, "--text-chars", "500")
    for review in (compact, full):
        votes = review["answer_distributions"][0]
        assert votes["unique"] == 2
        assert [(v["value"][-6:], v["count"]) for v in votes["top_values"]] == [
            ("Credit", 2),
            ("Refund", 1),
        ]
        groups = review["segment_summaries"][0]["groups"]
        assert [
            (g["count"], g["numeric_counts"]["answer.score"], g["means"])
            for g in groups
        ] == [
            (1, 0, {}),
            (2, 1, {"answer.score": 0}),
        ]
    assert all(
        len(v["value"]) == 40 and v["value_truncated"]
        for v in compact["answer_distributions"][0]["top_values"]
    )
    assert all(
        "value_truncated" not in v
        for v in full["answer_distributions"][0]["top_values"]
    )


def test_nested_answers_and_typed_group_labels(tmp_path):
    answers = [{"a": 1, "b": "x"}, {"b": "x", "a": 1}, ["1"], "['1']", "1", 1]
    rows = [
        (group, {"choice": value})
        for group, value in zip([None, "None", 1, "1", False, "False"], answers)
    ]
    review = review_file(
        saved(tmp_path, rows),
        "--column",
        "answer.choice",
        "--group-by",
        "scenario.district",
    )
    dist = review["answer_distributions"][0]
    assert dist["unique"] == 5
    assert dist["top_values"][0]["value_type"] == "object"
    assert dist["top_values"][0]["count"] == 2
    assert {v["value_type"] for v in dist["top_values"]} == {
        "object",
        "array",
        "string",
        "number",
    }
    groups = review["segment_summaries"][0]["groups"]
    assert len(groups) == 6 and all(g["count"] == 1 for g in groups)
    assert {(g["value"], g["value_type"]) for g in groups} == {
        ("None", "null"),
        ("None", "string"),
        ("1", "number"),
        ("1", "string"),
        ("False", "boolean"),
        ("False", "string"),
    }


def test_count_includes_rows_when_no_numeric_columns_are_reviewed(tmp_path):
    rows = [
        ("North", {"vote": "Yes"}),
        ("North", {"vote": None}),
        ("South", {"vote": "No"}),
    ]
    review = review_file(
        saved(tmp_path, rows),
        "--group-by",
        "scenario.district",
        "--column",
        "answer.vote",
        "--values",
        "1",
    )
    segment = review["segment_summaries"][0]
    assert segment["groups_truncated"] == 1
    assert segment["groups"][0]["count"] == 2
    assert segment["groups"][0]["numeric_counts"] == segment["groups"][0]["means"] == {}
    assert review["answer_distributions"][0]["values_truncated"] == 1


def test_joint_review_keeps_cell_denominators_and_bounds(tmp_path):
    path = saved(tmp_path, [
        ("01", {"phase": "early", "score": 0}),
        ("01", {"phase": "early", "score": None}),
        ("01", {"phase": "late", "score": 8}),
        (1, {"phase": "early", "score": None}),
    ])
    opts = ["--column", "answer.score", "--group-by", "scenario.district", "--group-by", "answer.phase"]
    report = review_file(path, *opts)
    assert len(report["segment_summaries"]) == 2
    joint = report["joint_segment_summary"]
    assert joint["group_by"] == ["scenario.district", "answer.phase"]
    observed = {
        (g["dimensions"]["scenario.district"]["value_type"], g["dimensions"]["answer.phase"]["value"]):
        (g["count"], g["numeric_counts"]["answer.score"], g["means"].get("answer.score"))
        for g in joint["groups"]
    }
    assert observed == {("string", "early"): (2, 1, 0), ("string", "late"): (1, 1, 8),
                        ("number", "early"): (1, 0, None)}
    assert review_file(path, *opts, "--values", "1")["joint_segment_summary"]["groups_truncated"] == 2
    assert "joint_segment_summary" not in review_file(path, "--group-by", "scenario.district")


def test_unknown_and_excessive_grouping_fields_are_actionable(tmp_path):
    path = saved(tmp_path, [("01", {"score": 1})])
    for fields in [("district_typo",), ("scenario.district", "answer.score", "model.model")]:
        args = [arg for field in fields for arg in ("--group-by", field)]
        response = CliRunner().invoke(app, ["results", "review", str(path), *args])
        assert response.exit_code == 2
        diagnostic = json.loads(response.output)["error"]
        assert diagnostic["code"] == "USAGE_ERROR" and diagnostic["suggestion"]


def test_inspect_local_results_gives_runnable_review_and_group_templates(tmp_path, monkeypatch):
    import shlex

    monkeypatch.chdir(tmp_path)
    source = saved(tmp_path, [("North", {"wait": 0, "phase": "before"})])
    target = "-clinic's pilot.ep"
    source.rename(target)
    runner = CliRunner()
    result = runner.invoke(app, ["inspect", "--", target])
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.stdout)["data"]
    review = shlex.split(receipt["commands"]["review"])
    assert review == ["ep", "results", "review", f"./{target}"]
    assert runner.invoke(app, review[1:]).exit_code == 0

    fields = {"ANSWER_COLUMN": "answer.wait", "GROUP_COLUMN": "scenario.district",
              "SECOND_GROUP_COLUMN": "answer.phase"}
    for template in receipt["command_templates"].values():
        args = [fields.get(arg, arg) for arg in shlex.split(template)[1:]]
        run = runner.invoke(app, args)
        assert run.exit_code == 0, run.output
        assert json.loads(run.stdout)["data"]["segment_summaries"][0]["groups"][0]["means"] == {"answer.wait": 0}
