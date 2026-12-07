import json

from click.testing import CliRunner

from edsl import (
    Agent,
    Model,
    QuestionFreeText,
    QuestionMultipleChoice,
    Scenario,
    Survey,
)
from edsl.__main__ import app


def invoke(*args, code=0):
    result = CliRunner().invoke(app, ["jobs", *map(str, args)])
    assert result.exit_code == code, result.output
    body = json.loads(result.stdout)
    return body["data" if code == 0 else "error"]


def test_rehearse_the_actual_versions(tmp_path):
    question = QuestionMultipleChoice(
        question_name="count",
        question_text="How many activities?",
        question_options="{{ scenario.options }}",
        include_comment=False,
    )
    job = (
        Survey([question])
        .by(Agent(name="E1"), Agent(name="E2"))
        .by(
            Scenario(arm="long", options=["0", "1", "2", "3", "4", "5"]),
            Scenario(arm="short", options=["0", "1", "2", "3", "4"]),
        )
        .by(Model("test"))
    )
    path = tmp_path / "job.ep"
    job.git.save(path, sync_coop=False)
    args = (
        "variants",
        path,
        "--group-by",
        "scenario.arm",
        "--unique-by",
        "agent.name",
        "--expect-interviews",
        2,
    )
    assert "scenario.arm" in invoke("variants", path)["available_fields"]
    detail = invoke(*args, code=5)["details"][0]
    assert (detail["planned_interviews"], detail["duplicate_keys"]) == (4, 2)
    assert (
        invoke("variants", path, "--unique-by", "scenario.missing", code=5)["code"]
        == "VALIDATION_ERROR"
    )
    assert (
        invoke(
            "variants", path, "--unique-by", "agent.name", "--unique-by", "scenario.arm"
        )["unique_keys"]
        == 4
    )

    job.zip_assign()
    paired = tmp_path / "paired.ep"
    job.git.save(paired, sync_coop=False)
    assignment = invoke(*[paired if arg == path else arg for arg in args])
    assert assignment["planned_interviews"] == assignment["unique_keys"] == 2
    for group in assignment["groups"]:
        assert group["interviews"] == 1
        index = group["interview_index"]
        is_short = group["values"]["scenario.arm"] == "short"
        prompt = invoke(
            "preview-prompt",
            paired,
            "count",
            "--interview-index",
            index,
            "--expect-comments",
            "false",
        )
        assert prompt["include_comment"] is False
        case = ("test-case", paired, "--interview-index", index)
        invoke(*case, "--responses", '{"count":"4"}', "--expect", '{"count":"4"}')
        reject = (*case, "--responses", '{"count":"5"}', "--expect-rejection", "count")
        if is_short:
            assert invoke(*reject)["validation_rejected"]
            assert (
                invoke(*reject, "-o", tmp_path / "invalid.ep", code=2)["code"]
                == "USAGE_ERROR"
            )
        else:
            invoke(*case, "--responses", '{"count":"5"}', "--expect", '{"count":"5"}')
            assert not invoke(*reject, code=5)["details"][0]["validation_rejected"]
        assert (
            invoke(
                "preview-prompt", paired, "count", "--expect-comments", "true", code=5
            )["code"]
            == "PROMPT_COMMENT_MISMATCH"
        )


def test_skipped_reply_is_not_a_validation_rejection(tmp_path):
    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name=name,
                question_text="Continue?",
                question_options=["yes", "no"],
            )
            for name in ("first", "later")
        ]
    )
    survey.add_stop_rule("first", "{{ first.answer }} == 'no'")
    job = survey.by(Model("test"))
    path = tmp_path / "skip.ep"
    job.git.save(path, sync_coop=False)
    err = invoke(
        "test-case",
        path,
        "--responses",
        '{"first":"no","later":"bad"}',
        "--expect-rejection",
        "later",
        code=5,
    )
    assert err["details"][0]["validation_rejected"] is False


def test_export_expands_schedule_in_order_with_models_and_repeated_rows(tmp_path):
    import csv

    job = (
        Survey(
            [
                QuestionFreeText(
                    question_name="review",
                    question_text="Review {{ scenario.case_id }}.",
                )
            ]
        )
        .by(Agent(name="Relief"), Agent(name="June"))
        .by(
            Scenario(case_id="007", tags=["urgent", "call"]),
            Scenario(case_id="07", tags=[]),
        )
        .by(Model("test"))
    )
    job.assign([(1, 1, 0), (1, 0, 0), (1, 1, 0)])
    source, report = tmp_path / "job.ep", tmp_path / "sheets" / "planned.csv"
    job.git.save(source, sync_coop=False)
    original = source.read_bytes()
    fields = [
        "scenario.case_id",
        "agent.name",
        "model.model",
        "model.inference_service",
        "scenario.tags",
    ]
    args = ["variants", source, "--output", report]
    for field in fields:
        args.extend(["--column", field])
    result = invoke(*args, "--group-by", "model.model", "--expect-interviews", 3)
    assert result["groups"][0]["interviews"] == 3
    assert result["saved"] == {"path": str(report), "rows": 3, "columns": fields}
    with report.open(newline="") as stream:
        first, *rows = csv.reader(stream)
    assert first == fields
    assert rows == [
        ["07", "June", "test", "test", "[]"],
        ["007", "June", "test", "test", '["urgent", "call"]'],
        ["07", "June", "test", "test", "[]"],
    ]
    assert set(fields) <= set(invoke("variants", source)["available_fields"])
    prior = report.read_bytes()
    assert (
        invoke(*args, "--unique-by", "scenario.case_id", code=5)["code"]
        == "ASSIGNMENT_MISMATCH"
    )
    assert (
        invoke(*args, "--column", "scenario.absent", code=5)["code"]
        == "VALIDATION_ERROR"
    )
    assert report.read_bytes() == prior
    assert (
        invoke("variants", source, "--csv", source, "--column", "agent.name", code=2)[
            "code"
        ]
        == "USAGE_ERROR"
    )
    assert source.read_bytes() == original


def test_inspect_suggests_runnable_schedule_for_saved_job(tmp_path, monkeypatch):
    import csv
    import shlex

    monkeypatch.chdir(tmp_path)
    job = (
        Survey([QuestionFreeText(question_name="review", question_text="Review {{ scenario.case_id }}.")])
        .by(Agent(name="Rae"))
        .by(Scenario(case_id="007", extra_id=None), Scenario(case_id="07", extra_id="B"))
        .by(Model("test"))
    )
    job.assign([(0, 1, 0), (0, 0, 0), (0, 1, 0)])
    source = "-reviewer's pilot.ep"
    job.git.save(source, sync_coop=False)
    runner = CliRunner()
    response = runner.invoke(app, ["inspect", "--", source])
    assert response.exit_code == 0, response.output
    commands = json.loads(response.output)["data"]["commands"]
    markdown = runner.invoke(app, ["inspect", "--markdown", "--", source])
    assert markdown.exit_code == 0
    assert commands["list_schedule_fields"] in markdown.output
    historical = runner.invoke(app, ["inspect", "--markdown", "--ref", "HEAD", "--", source])
    assert historical.exit_code == 0
    assert commands["list_schedule_fields"] not in historical.output
    for command in commands.values():
        args = shlex.split(command)
        assert args[0] == "ep"
        result = runner.invoke(app, args[1:])
        assert result.exit_code == 0, result.output
    with open("schedule.csv", newline="") as stream:
        assert list(csv.reader(stream)) == [
            ["scenario.case_id", "agent.name", "model.model"],
            ["07", "Rae", "test"], ["007", "Rae", "test"], ["07", "Rae", "test"],
        ]
    previous = runner.invoke(app, ["inspect", "--ref", "HEAD", "--", source])
    assert previous.exit_code == 0, previous.output
    assert "export_schedule_csv" not in json.loads(previous.output)["data"].get("commands", {})


def test_audit_blinded_crossover_from_realized_assignments(tmp_path):
    import csv
    import shlex

    job = (
        Survey([QuestionFreeText(question_name="taste", question_text="Taste {{ cup }}.")])
        .by(Agent(name="Ari"))
        .by(Scenario(cup="07"), Scenario(cup="007"))
        .by(Model("test"))
    )
    source = tmp_path / "blinded.ep"
    job.git.save(source, sync_coop=False)
    assert "treatment.condition" not in invoke("variants", source)["available_fields"]
    err = invoke("variants", source, "--group-by", "treatment.condition", code=5)
    assert "no assigned treatment condition" in err["message"]
    job.set_treatment_assignment({
        "version": 1, "conditions": {"red": 0, "blue": 1}, "unit": "agent_iteration",
        "planned_iterations": 3,
        "schedule": {f"agent:0|iteration:{i}": arm for i, arm in enumerate(["blue", "red", "blue"])},
    })
    source = tmp_path / "scheduled.ep"
    job.git.save(source, sync_coop=False)
    fields = invoke("variants", source)["available_fields"]
    assert {"iteration", "treatment.condition", "scenario.cup"} <= set(fields)
    report = tmp_path / "rounds.csv"
    invoke("variants", source, "--csv", report, "--column", "iteration",
           "--column", "treatment.condition", "--column", "scenario.cup")
    with report.open(newline="") as stream:
        assert list(csv.reader(stream))[1:] == [
            ["1", "red", "07"], ["0", "blue", "007"], ["2", "blue", "007"]
        ]
    audit = invoke("variants", source, "--unique-by", "agent.name",
                   "--unique-by", "treatment.condition", code=5)["details"][0]
    assert audit["duplicate_examples"] == [
        {"values": {"agent.name": "Ari", "treatment.condition": "blue"}, "interviews": 2}
    ]
    result = CliRunner().invoke(app, ["inspect", str(source)])
    assert result.exit_code == 0, result.output
    flags = shlex.split(json.loads(result.output)["data"]["commands"]["export_schedule_csv"])
    assert {"iteration", "treatment.condition"} <= set(flags)


def test_report_unused_source_rows_and_export_named_fields(tmp_path):
    import csv

    survey = Survey([QuestionFreeText(question_name="review", question_text="Review {{ ticket }}.")])
    job = (survey.by(Agent(name="Alex", traits={"desk": "A"}), Agent(name="Alex", traits={"desk": "B"}))
           .by(Scenario(ticket="007"), Scenario(ticket="07"))
           .by(Model("test", temperature=0.2), Model("test", temperature=0.8)))
    job.assign([(0, 0, 0), (0, 0, 0)])
    source, dest = tmp_path / "job.ep", tmp_path / "report.csv"
    job.git.save(source, sync_coop=False)
    opts = ("--unassigned", "agent.name", "--unassigned", "agent.desk",
            "--unassigned", "scenario", "--unassigned", "model.temperature")
    args = ("variants", source, *opts, "--csv", dest, "--field", "scenario.ticket", "ticket",
            "--field", "agent.name", "reviewer")
    data = invoke(*args)
    assert data["unassigned"] == {
        "agent": [{"index": 1, "agent.name": "Alex", "agent.desk": "B"}],
        "scenario": [{"index": 1}],
        "model": [{"index": 1, "model.temperature": 0.8}],
    }
    with dest.open(newline="") as stream:
        assert list(csv.reader(stream)) == [["ticket", "reviewer"], ["007", "Alex"], ["007", "Alex"]]
    assert data["saved"]["headings"] == ["ticket", "reviewer"]
    before = dest.read_bytes()
    invoke(*args, "--field", "model.model", "ticket", code=2)
    invoke(*args, "--unassigned", "scenario.missing", code=5)
    assert dest.read_bytes() == before

    job.assign([])
    job.git.save(source, sync_coop=False)
    empty = invoke("variants", source, "--unassigned", "agent.name")
    assert empty["planned_interviews"] == 0
    assert empty["unassigned"]["agent"] == [{"index": n, "agent.name": "Alex"} for n in range(2)]
