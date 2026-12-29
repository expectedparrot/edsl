"""Offline grading, categorical comparisons and calibration on saved Results."""

import csv
import json

import pytest
from click.testing import CliRunner
from edsl import Agent, Model, QuestionFreeText, Results, Scenario, Survey
from edsl.__main__ import app
from edsl.results import Result


def sample(*answers, ids=None, groups=None):
    names = dict.fromkeys(name for row in answers for name in row)
    survey = Survey(
        [QuestionFreeText(question_name=name, question_text=name) for name in names]
    )
    model = Model("test")
    return Results(
        survey=survey,
        data=[
            Result(
                agent=Agent(name=ids[i] if ids else f"{i:03}"),
                scenario=Scenario({"region": groups[i] if groups else "N"}),
                model=model,
                iteration=0,
                answer=row,
                survey=survey,
                metadata={"source": "panel"},
                cache_used_dict={name: True for name in row},
            )
            for i, row in enumerate(answers)
        ],
    )


def invoke(*args, code=0, warnings=False):
    result = CliRunner().invoke(app, ["results", *map(str, args)])
    assert result.exit_code == code, (result.stdout, result.exception)
    body = json.loads(result.stdout)
    assert body["status"] == ("error" if code else "ok")
    if code:
        return body["error"]
    assert bool(body["warnings"]) == warnings
    return body["data"]


def save(results, path):
    results.git.save(path, sync_coop=False)
    return path


def test_legacy_scalar_key_and_missing_counts():
    row = sample({"one": "a", "two": 1, "three": False, "four": " ", "extra": 23})[0]
    assert row.score_with_answer_key(
        {"one": "cat", "two": 2, "three": 0, "four": "z", "absent": "no"}
    ) == {"correct": 0, "incorrect": 3, "missing": 2}
    assert row.score_with_answer_key({"two": [0, 1], "three": False})["correct"] == 2


def test_grade_item_types_and_regrade():
    r = sample(
        {"q": False, "multi": ["B", "A"], "essay": "fair"},
        {"q": 0, "multi": ["B", "C"], "essay": "good"},
        {"q": None, "multi": ["A"]},
    )
    key = {
        "q": [False, "no"],
        "multi": {"checkbox": ["A", "B"], "points": 4, "partial_credit": True},
        "essay": {"rubric": {"fair": 1, "good": 3}},
    }
    report = r.score(key, id_field="persona.name")
    assert report["possible"] == 8
    assert [x["earned"] for x in report["rows"]] == [6, 3, 2]
    assert report["rows"][2]["id"] == "002"
    assert report["item_counts"]["multi"] == dict(
        correct=1, incorrect=1, partial=1, missing=0
    )
    assert report["item_counts"]["essay"]["missing"] == 1
    assert r.score({"multi": {"checkbox": ["A", "B"]}})["rows"][2]["earned"] == 0
    assert r.score({"essay": {"rubric": {"fair": 2, "good": 4}}})["mean_earned"] == 2
    assert r[0].answer["multi"] == ["B", "A"]


@pytest.mark.parametrize(
    "key",
    [
        {},
        {"typo": "a"},
        {"q": {"correct": 1, "points": -1}},
        {"q": {"correct": 1, "any_of": [1]}},
        {"q": {"rubric": {"other": 1}}},
        {"q": {"checkbox": ["A", "A"]}},
        {"q": {"any_of": []}},
        {"q": {"correct": True, "points": float("nan")}},
    ],
)
def test_invalid_keys(key):
    with pytest.raises(ValueError):
        sample({"q": "a"}).score(key)


def test_score_cli_round_trip(tmp_path):
    path = save(sample({"q": "private answer"}, {"q": "B"}), tmp_path / "original.ep")
    key = tmp_path / "key.json"
    key.write_text('{"q":{"correct":"private answer","points":3}}')
    scored = tmp_path / "scored.ep"
    data = invoke(
        "score",
        path,
        "--key",
        key,
        "--id-field",
        "agent.name",
        "--limit",
        1,
        "-o",
        scored,
    )
    assert data["truncated"] and len(data["rows"]) == 1 and data["row_count"] == 2
    assert "private answer" not in json.dumps(data)
    r = Results.git.load(scored, sync_coop=False)
    assert [row.metadata["score"] for row in r] == [3, 0]
    assert r[0].metadata["score_items"]["q"]["status"] == "correct"
    assert r[0].metadata["source"] == "panel"
    assert r[0].answer == {"q": "private answer"}
    assert "score" not in Results.git.load(path, sync_coop=False)[0].metadata
    dest = tmp_path / "items.csv"
    invoke("score", path, "--key", '{"q":"B"}', "--limit", 0, "-o", dest)
    with dest.open() as stream:
        rows = list(csv.DictReader(stream))
    assert [row["status"] for row in rows] == ["incorrect", "correct"]
    assert (
        invoke("score", path, "--key", '{"bad":2}', code=5)["code"]
        == "VALIDATION_ERROR"
    )
    invoke("score", scored, "--key", key, "-o", tmp_path / "dup.ep", code=5)
    assert not (tmp_path / "dup.ep").exists()


def test_classification_weights_and_undefined_metrics():
    r = sample(
        {"truth": "x", "guess": "x", "w": 3},
        {"truth": "y", "guess": "x", "w": 1},
        {"truth": "y", "guess": "z", "w": 0},
        {"truth": "", "guess": None, "w": 8},
    )
    report = r.classification("answer.truth", "answer.guess", weight="answer.w")
    assert report["n"] == 3 and report["incomplete_pairs"] == 1
    assert report["missing_reference"] == report["missing_prediction"] == 1
    assert report["accuracy"] == pytest.approx(1 / 3)
    assert report["weighted"]["accuracy"] == 0.75 and report["weight_sum"] == 4
    x, y, z = report["per_class"]
    assert (x["precision"], x["recall"], x["f1"], x["tn"]) == (0.5, 1, 2 / 3, 1)
    assert y["precision"] is None and z["recall"] is None
    assert report["averages"]["macro"]["precision"] == 0.25
    assert report["averages"]["micro"]["f1"] == pytest.approx(1 / 3)
    assert report["averages"]["weighted"]["f1"] == pytest.approx(2 / 9)
    json.dumps(report, allow_nan=False)


def test_keyed_comparison_shuffled_and_unmatched(tmp_path):
    pred = sample({"label": "A"}, {"label": "B"}, {"label": ""}, {"label": "C"})
    gold = sample(
        {"label": "B"},
        {"label": "A"},
        {"label": "X"},
        {"label": "A"},
        ids=["001", "000", "004", "002"],
    )
    data = invoke(
        "classification",
        save(pred, tmp_path / "pred.ep"),
        "--against",
        save(gold, tmp_path / "gold.ep"),
        "--reference",
        "answer.label",
        "--prediction",
        "answer.label",
        "--on",
        "agent.name",
        warnings=True,
    )
    assert data["accuracy"] == 1 and data["n"] == 2 and data["matched"] == 3
    assert data["unmatched_predictions"] == data["unmatched_references"] == 1
    assert data["missing_prediction"] == 1
    for on in [(), ["scenario.region"], ["answer.label"], ["agent.missing"]]:
        with pytest.raises(ValueError):
            pred.classification("answer.label", "answer.label", against=gold, on=on)


def test_agreement_wide(tmp_path):
    r = sample(
        {"a": "A", "b": "A", "c": "A"},
        {"a": "A", "b": "B", "c": "B"},
        {"a": "B", "b": "B", "c": "A"},
        {"a": "B", "b": "B", "c": None},
    )
    report = invoke(
        "agreement",
        save(r, tmp_path / "votes.ep"),
        "--column",
        "answer.a",
        "--column",
        "answer.b",
        "--column",
        "answer.c",
        warnings=True,
    )
    assert report["items"] == 4 and report["complete_items"] == 3
    assert report["observed_agreement"] == pytest.approx(5 / 9)
    assert report["fleiss_kappa"] == pytest.approx(0.1)
    assert report["pairwise"][0]["cohen_kappa"] == 0.5
    assert report["pairwise"][1]["n"] == 3
    assert report["blank_ratings"] == 1 and not report["absent_ratings"]


def test_agreement_long_duplicates_and_degenerate_cases():
    r = sample(
        {"coder": "A", "vote": 0},
        {"coder": "B", "vote": False},
        {"coder": "B", "vote": 0},
        {"coder": "A", "vote": False},
        {"coder": "A", "vote": None},
        ids=["01", "01", "02", "02", "03"],
    )
    options = dict(rater="answer.coder", rating="answer.vote", on="agent.name")
    report = r.agreement(**options)
    assert report["pairwise"][0]["cohen_kappa"] == report["fleiss_kappa"] == -1
    assert report["absent_ratings"] == report["blank_ratings"] == 1
    with pytest.raises(ValueError, match="Duplicate"):
        r.agreement(**{**options, "on": "scenario.region"})
    report = sample({"a": "A", "b": "A"}).agreement(["answer.a", "answer.b"])
    assert report["observed_agreement"] == 1
    assert report["fleiss_kappa"] is report["pairwise"][0]["cohen_kappa"] is None


def test_rake_results_and_audit(tmp_path):
    r = sample(
        {"x": 4, "y": "yes"},
        {"x": None, "y": "no"},
        {"x": 2, "y": "no"},
        {"x": 0, "y": "no"},
        groups="NSSS",
    )
    path = save(r, tmp_path / "sample.ep")
    targets = tmp_path / "targets.csv"
    targets.write_text(
        "variable,category,target_share\nscenario.region,N,.5\nscenario.region,S,.5\n"
    )
    check = tmp_path / "check.csv"
    check.write_text(
        "variable,category,target_share\nanswer.y,yes,.4\nanswer.y,no,.6\n"
    )
    dest = tmp_path / "weighted.ep"
    args = (
        "rake",
        path,
        "--targets",
        targets,
        "--id-field",
        "agent.name",
        "--cap",
        "2",
    )
    report = invoke(*args, "--holdout", check, "-o", dest)
    assert report["holdout"][0]["bounded_error_pp"] == pytest.approx(10)
    assert report["bounded"]["effective_n"] == pytest.approx(3)
    data = invoke(
        "weights", dest, "--weight", "metadata.bounded_weight", "--column", "answer.x"
    )
    assert data["answered"] == 3 and data["weighted_mean"] == pytest.approx(2.8)
    assert data["weight_sum"] == pytest.approx(4)
    weighted = Results.git.load(dest, sync_coop=False)
    assert weighted[0].metadata["bounded_weight"] == 2
    assert weighted[0].metadata["source"] == "panel"
    assert "bounded_weight" not in Results.git.load(path, sync_coop=False)[0].metadata
    invoke(*args, "--holdout", targets, code=5)
    invoke(
        "rate",
        dest,
        "--column",
        "answer.y",
        "--value",
        "yes",
        "--weight",
        "metadata.bounded_weight",
    )


@pytest.mark.parametrize("value", [0, -1, True, None, float("inf"), "NaN"])
def test_invalid_weights(value):
    with pytest.raises(ValueError):
        sample({"w": value}).weight_summary("answer.w")


def test_recorded_points_and_provenance():
    r = sample({"review": 1.5}, {"review": 0}, {"review": None})
    r[0].order = 7
    r.results_uuid = "original"
    scored, report = r.with_scores({"review": {"out_of": 2}})
    assert report["mean_earned"] == 0.5
    assert scored[0].metadata["score_fraction"] == 0.75
    assert scored[0].data["cache_used_dict"] == {"review": True}
    assert scored[0].order == 7 and scored.results_uuid == "original"
    assert "score" not in r[0].metadata
    assert (
        scored.weight_summary("metadata.score", column="answer.review")["weighted_mean"]
        == 1.5
    )
    with pytest.raises(ValueError, match="exceed"):
        r.score({"review": {"out_of": 1}})
    with pytest.raises(ValueError, match="one value"):
        r.with_metadata_columns(field=[1])


def test_missing_comparisons_and_aliases():
    r = sample({"a": None, "b": "x"})
    report = r.classification("answer.a", "answer.b")
    assert report["accuracy"] is None and report["reference_coverage"] == 0
    assert report["confusion_matrix"] == []
    assert r.agreement(["answer.a", "answer.b"])["fleiss_kappa"] is None
    with pytest.raises(ValueError):
        r.classification("persona.name", "answer.b", against=r, on="agent.name")
    with pytest.raises(ValueError):
        r.agreement(on="agent.name", rater="persona.name", rating="answer.b")
    with pytest.raises(ValueError):
        r.agreement(["agent.name", "persona.name"])


def test_composite_keys_and_weights_cli(tmp_path):
    pred = sample(
        {"label": "Y", "w": 3}, {"label": "Y", "w": 1}, ids=["01", "01"], groups="NS"
    )
    gold = sample({"label": "N"}, {"label": "Y"}, ids=["01", "01"], groups="SN")
    data = invoke(
        "classification",
        save(pred, tmp_path / "pred.ep"),
        "--against",
        save(gold, tmp_path / "gold.ep"),
        "--reference",
        "answer.label",
        "--prediction",
        "answer.label",
        "--on",
        "agent.name",
        "--on",
        "scenario.region",
        "--weight",
        "answer.w",
    )
    assert data["reference_coverage"] == 1 and data["accuracy"] == 0.5
    assert data["weighted"]["accuracy"] == 0.75


def test_holdout_includes_unsupported_categories():
    r = sample({"flag": "yes"}, {"flag": "yes"}, groups="NS")
    margins = [
        dict(variable="scenario.region", category=c, target_share=0.5) for c in "NS"
    ]
    checks = [
        dict(variable="answer.flag", category=c, target_share=0.5)
        for c in ("yes", "no")
    ]
    weighted, report = r.rake(margins, holdout=checks, id_field="agent.name", cap=2)
    assert report["holdout"][1]["bounded_error_pp"] == -50
    assert report["holdout"][1]["count"] == 0
    assert [row.metadata["bounded_weight"] for row in weighted] == [1, 1]
    with pytest.raises(ValueError, match="No respondents"):
        r.rake(checks, id_field="agent.name", cap=2)


def test_score_preserves_key_on_output_conflict(tmp_path):
    path = save(sample({"q": 1}), tmp_path / "r.ep")
    key = tmp_path / "key.json"
    key.write_text('{"q":1}')
    out = tmp_path / "export.csv"
    out.symlink_to(key)
    invoke("score", path, "--key", key, "-o", out, code=5)
    assert key.read_text() == '{"q":1}'


def test_rake_distinguishes_numeric_text_and_boolean_categories():
    r = sample(*({"x": x} for x in (1, 1.0, "1", True, 0, False)))
    targets = [
        dict(variable="answer.x", category=category, target_share=share)
        for category, share in [
            (1, 0.2),
            ("1", 0.3),
            (True, 0.1),
            (0, 0.1),
            (False, 0.3),
        ]
    ]
    weighted, report = r.rake(targets, id_field="agent.name", cap=2)
    assert [r.metadata["bounded_weight"] for r in weighted] == pytest.approx(
        [0.6, 0.6, 1.8, 0.6, 0.6, 1.8]
    )
    assert [cell["count"] for cell in report["margins"]] == [2, 1, 1, 1, 1]
    assert [type(cell["category"]) for cell in report["margins"]] == [
        int,
        str,
        bool,
        int,
        bool,
    ]
    with pytest.raises(ValueError, match="Duplicate target"):
        r.rake(targets + [dict(targets[0], category=1.0)], id_field="agent.name", cap=2)
    with pytest.raises(ValueError, match="No target"):
        sample({"x": "1"}).rake(
            [dict(targets[0], target_share=1)], id_field="agent.name", cap=2
        )


def test_rake_csv_targets_follow_saved_results_types(tmp_path):
    r = sample(
        {"x": 1.0, "flag": False}, {"x": 1, "flag": True}, {"x": 2, "flag": True}
    )
    path = save(r, tmp_path / "responses.ep")
    targets = tmp_path / "targets.csv"
    targets.write_text(
        "variable,category,target_share\nanswer.x,1,.5\nanswer.x,2.0,.5\n"
    )
    holdout = tmp_path / "checks.csv"
    holdout.write_text(
        "variable,category,target_share\nanswer.flag,false,.5\nanswer.flag,true,.5\n"
    )
    args = ("rake", path, "--targets", targets, "--id-field", "agent.name", "--cap", 2)
    report = invoke(*args, "--holdout", holdout)
    assert [cell["count"] for cell in report["margins"]] == [2, 1]
    assert report["margins"][0]["category"] == 1
    assert report["holdout"][0]["category"] is False
    assert report["holdout"][0]["bounded_share"] == pytest.approx(0.25)
    targets.write_text(
        "variable,category,target_share\nanswer.x,1,.5\nanswer.x,1.0,.5\n"
    )
    assert "Duplicate target" in invoke(*args, code=5)["message"]


def test_rake_mixed_results_need_typed_csv_targets(tmp_path):
    path = save(sample({"x": 1.0}, {"x": "1"}), tmp_path / "mixed.ep")
    targets = tmp_path / "targets.csv"
    args = ("rake", path, "--targets", targets, "--id-field", "agent.name", "--cap", 2)
    targets.write_text("variable,category,target_share\nanswer.x,1,1\n")
    assert "category_type" in invoke(*args, code=5)["message"]
    targets.write_text(
        "variable,category,target_share,category_type\n"
        "answer.x,1,.25,number\nanswer.x,1,.75,text\n"
    )
    report = invoke(*args)
    assert [cell["category"] for cell in report["margins"]] == [1, "1"]
    assert [cell["bounded_share"] for cell in report["margins"]] == pytest.approx(
        [0.25, 0.75]
    )


def test_rake_csv_keeps_text_codes_distinct(tmp_path):
    targets = tmp_path / "targets.csv"
    targets.write_text("variable,category,target_share\ncode,01,.4\ncode,1,.6\n")
    respondents = tmp_path / "respondents.csv"
    respondents.write_text("id,code\na,01\nb,1\n")
    report = invoke(
        "rake", respondents, "--targets", targets, "--id-field", "id", "--cap", 2
    )
    assert [row["category"] for row in report["margins"]] == ["01", "1"]


@pytest.mark.parametrize(
    "category,kind", [("1", "boolean"), ("NaN", "number"), ("no", "typo")]
)
def test_rake_invalid_typed_csv_categories(tmp_path, category, kind):
    path = save(sample({"x": 1}), tmp_path / "responses.ep")
    targets = tmp_path / "targets.csv"
    targets.write_text(
        f"variable,category,target_share,category_type\nanswer.x,{category},1,{kind}\n"
    )
    error = invoke(
        "rake",
        path,
        "--targets",
        targets,
        "--id-field",
        "agent.name",
        "--cap",
        2,
        code=5,
    )
    assert error["code"] == "VALIDATION_ERROR"
