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

    results = make().mutate("score = 1")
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


def test_completed_model_answers_do_not_prove_presentation_order(tmp_path):
    from edsl import Agent, Model, Scenario
    from edsl.results import Result

    survey = Survey(
        [QuestionFreeText(question_name=q, question_text=q) for q in ("x", "y")]
    )
    model_row = Result(
        agent=Agent(),
        model=Model("test"),
        scenario=Scenario(),
        iteration=0,
        answer={"x": "done", "y": "done"},
        randomization={
            "planned_question_order": ["x", "y"],
            "exposure_order_basis": "answer_completion_time",
            "exposure_order": ["y", "x"],
            "exposure_events": {
                q: {"presented": True, "answered": True} for q in ("x", "y")
            },
        },
    )
    path = tmp_path / "dry-run.ep"
    Results(survey=survey, data=[model_row]).git.save(path, sync_coop=False)
    result = CliRunner().invoke(app, ["results", "exposure", str(path)])
    assert result.exit_code == 0, result.output
    row = json.loads(result.output)["data"]["rows"][0]
    assert row["planned_question_order"] == ["x", "y"]
    assert row["answer_completion_order"] == ["y", "x"]
    assert row["all_presented"] is True
    assert row["first_question"] is None
    assert row["start_time_groups"] == []


def test_sql_and_outcomes_reconcile_display_without_inferring_it_from_answers(tmp_path):
    from edsl import QuestionList, QuestionNumerical

    survey = Survey([
        QuestionFreeText(question_name="note", question_text="Any comments?"),
        QuestionNumerical(question_name="count", question_text="How many?"),
        QuestionList(question_name="names", question_text="Which names?"),
    ])
    # Absent event field, explicit unknown, and event-only evidence are distinct.
    cases = [(True, {}, "  \t"), (True, {"presented": None}, "text"),
             (None, {"presented": False}, None), (False, {"presented": True}, None)]
    rows = []
    for n, (raw, event, answer) in enumerate(cases):
        rows.append({
            "response_uuid": str(n),
            "response_json_string": json.dumps({
                "note": {"question_presented": raw, "answer": answer},
                "count": {"answer": 0}, "names": {"answer": []},
            }),
            "randomization_json_string": json.dumps({"exposure_events": {"note": event}}),
        })
    source = tmp_path / "responses.ep"
    Results.from_human_responses(survey, rows).git.save(source, sync_coop=False)
    runner = CliRunner()
    args = ["results", "sql", str(source), "--column", "iteration.iteration"]
    query = ("SELECT [presented.note] AS display, [has_answer.note] AS filled,"
             " [has_answer.count] AS zero, [has_answer.names] AS empty FROM self ORDER BY rowid")
    response = runner.invoke(app, [*args, "--exposure", "note", "--exposure", "count",
                                   "--exposure", "names", "--query", query])
    assert response.exit_code == 0, response.output
    observed = json.loads(response.output)["data"]["rows"]
    expected = [(1, 0), (None, 1), (0, 0), (1, 0)]
    assert [(r["display"], r["filled"]) for r in observed] == expected
    assert all(r["zero"] == r["empty"] == 1 for r in observed)
    audit = runner.invoke(app, ["results", "outcomes", str(source), "--question", "note"])
    assert audit.exit_code == 0, audit.output
    outcomes = json.loads(audit.output)["data"]["rows"]
    assert [(r["presented"], r["has_answer"]) for r in outcomes] == expected
    assert outcomes[2]["status"] == "skipped" and outcomes[3]["status"] != "skipped"
    report = tmp_path / "previous.csv"
    report.write_text("keep")
    invalid = runner.invoke(app, [*args, "--exposure", "typo", "--query", "SELECT * FROM self", "-o", str(report)])
    assert invalid.exit_code == 5 and "typo" in invalid.output
    assert report.read_text() == "keep"


def test_option_audit_distinguishes_missing_and_conflicting_evidence():
    from edsl.cli_commands.results_exposure import _option_audit

    row = {
        "question_to_attributes": {"pick": {"question_options": ["A", "B"]}},
        "answer": {"pick": "B"},
        "randomization": {"option_orders": {"pick": ["B", "A"]}},
    }
    audit = _option_audit(row, "pick")
    assert audit["displayed"] is None
    assert audit["order_matches"] is None
    assert audit["answer_position"] is None
    row["question_to_attributes"]["pick"]["presentation"] = {"version": 1}
    audit = _option_audit(row, "pick")
    assert audit["order_matches"] is False
    assert audit["answer_position"] == 2
