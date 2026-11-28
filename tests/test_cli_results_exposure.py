import json

from click.testing import CliRunner

from edsl import QuestionFreeText, Results, Survey
from edsl.__main__ import app
from edsl.results.exposure_order import presentation_order


def audit(*starts):
    events = {
        str(i): {"presented": True, "started_at": t} for i, t in enumerate(starts)
    }
    return presentation_order(events, list(events))


def test_compare_instants_preserving_precision_and_ties():
    prefix = "2026-07-03T"
    for starts in [
        ["08:00:00-04:00", "12:00:00.001Z"],
        ["12:00:00.000000001Z", "12:00:00.000000002+0000"],
        ["12:00:00", "12:00:01Z"],
    ]:
        assert audit(*(prefix + t for t in starts))["first_question"] == "0"
    report = audit(prefix + "12:00:00Z", prefix + "08:00:00.000-04:00")
    assert report["first_question"] is None
    assert report["start_time_groups"] == [["0", "1"]]
    for invalid in ("yesterday", None, prefix + "25:00:00Z", prefix + "12:00:00+00:90"):
        report = audit(prefix + "12:00:00Z", invalid)
        assert report["first_question"] is None
        assert report["without_usable_start"] == ["1"]


def test_old_package_and_equal_start_renaming(tmp_path):
    survey = Survey(
        [QuestionFreeText(question_name=n, question_text=n) for n in ("x", "y")]
    )
    entries = {
        "x": {"question_presented": True, "started_at": "2026-01-01T01:10:01+01:00"},
        "y": {"question_presented": True, "started_at": "2026-01-01T00:10:00Z"},
    }

    def make():
        return Results.from_human_responses(
            survey,
            [
                {
                    "response_uuid": "pilot",
                    "response_json_string": json.dumps(entries),
                    "scenario_json_string": json.dumps({"session": "013"}),
                }
            ],
        )

    results = make()
    provenance = results[0]["randomization"]
    assert provenance["exposure_order"] == ["y", "x"]
    assert provenance["exposure_order_basis"] == "question_start_time"
    # Simulate the flat lexical order in a previously saved package.
    provenance["exposure_order"] = ["x", "y"]
    path = tmp_path / "field.ep"
    results.git.save(path, sync_coop=False)
    original = path.read_bytes()
    run = CliRunner().invoke(
        app,
        ["results", "exposure", "--file", str(path), "--column", "scenario.session"],
    )
    assert run.exit_code == 0, run.output
    row = json.loads(run.output)["data"]["rows"][0]
    assert row["columns"] == {"scenario.session": "013"}
    assert row["first_question"] == "y"
    assert path.read_bytes() == original
    entries["x"]["started_at"] = "2026-01-01T01:10:00+01:00"
    result = make()[0].rename({"x": "first"})
    assert result["randomization"]["exposure_order_ties"] == [["first", "y"]]


def test_missing_and_explicit_false_are_distinct():
    events = {"x": {"presented": True, "started_at": "2026-05-01T12:00:00Z"}}
    report = presentation_order(events, ["x", "y"])
    assert report["all_presented"] is None
    assert report["presentation_unknown"] == ["y"]
    assert report["first_question"] is None
    events["y"] = {"presented": False}
    report = presentation_order(events, ["x", "y"])
    assert report["all_presented"] is False
    assert report["not_presented"] == ["y"]
    assert presentation_order(events, ["x"])["first_question"] == "x"
