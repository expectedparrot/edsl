import json

from click.testing import CliRunner

from edsl import QuestionBudget, QuestionDemand, Survey
from edsl.__main__ import app


def test_mixed_batch_returns_every_actual_observation_and_preserves_source(tmp_path):
    study = Survey([QuestionBudget.example(), QuestionDemand.example()])
    source = tmp_path / "survey.ep"
    study.git.save(source, sync_coop=False)
    original = source.read_bytes()
    budget, demand = study.question_names
    cases = [
        {
            "case_id": "balanced",
            "question": budget,
            "answer": [0, 25, 25, 50],
            "expected": "accept",
        },
        {"question": budget, "answer": [0, 25, 25, 49], "expected": "reject"},
        {"question": demand, "answer": [0, 1, 2, 3], "expected": "reject"},
        {"question": demand, "answer": [1, 0, -1, 0]},
    ]
    runner = CliRunner()
    args = ["surveys", "check-answers", str(source)]
    result = runner.invoke(app, [*args, "--cases", "-"], input=json.dumps(cases))
    assert result.exit_code == 5, result.output
    checks = json.loads(result.output)["error"]["details"]
    assert [c["observed"] for c in checks] == ["accept", "reject", "accept", "reject"]
    assert checks[0]["case_id"] == "balanced" and checks[0]["normalized_answer"] == [
        0,
        25,
        25,
        50,
    ]
    assert checks[1]["passed"] and checks[1]["reason"] and checks[2]["passed"] is False
    assert "passed" not in checks[3]
    result = runner.invoke(
        app, [*args, "--case", json.dumps(cases[0]), "--case", json.dumps(cases[1])]
    )
    assert (
        result.exit_code == 0 and len(json.loads(result.output)["data"]["checks"]) == 2
    )
    for values in (
        [dict(cases[0], question="missing")],
        [cases[0], cases[0]],
        [dict(cases[0], expected=None)],
        [dict(cases[0], anser=0)],
        [],
    ):
        result = runner.invoke(app, [*args, "--cases", "-"], input=json.dumps(values))
        assert result.exit_code == 2 and json.loads(result.output)["status"] == "error"
    assert source.read_bytes() == original


def test_rank_rejections_preserve_batch_and_file_errors_return_json(tmp_path):
    from edsl import QuestionRank

    q = QuestionRank.example(use_code=True)
    path = tmp_path / "rank.ep"
    Survey([q]).git.save(path, sync_coop=False)
    args = ["surveys", "check-answers", str(path)]
    runner = CliRunner()
    cases = [{"question": q.question_name, "answer": v} for v in ([[], []], [0, 1])]
    report = tmp_path / "report.csv"
    result = runner.invoke(app, [*args, "--cases", "-", "--output", str(report)], input=json.dumps(cases))
    assert result.exit_code == 0, result.output
    assert [r["observed"] for r in json.loads(result.stdout)["data"]["checks"]] == ["reject", "accept"]
    assert report.is_file()
    bad_file = runner.invoke(app, [*args, "--cases", str(tmp_path)])
    assert json.loads(bad_file.stdout)["error"]["code"] == "IO_ERROR"


def test_export_mismatches_but_keep_report_on_invalid_input(tmp_path):
    import csv

    source = tmp_path / "survey.ep"
    q = QuestionBudget.example()
    Survey([q]).git.save(source, sync_coop=False)
    report = tmp_path / "audit.csv"
    cases = tmp_path / "input.csv"
    case = {
        "case_id": "subtotal, low",
        "question": q.name,
        "answer": [0, 10, 10, 10],
        "expected": "accept",
    }
    cases.write_text(json.dumps([case]))
    args = [
        "surveys",
        "check-answers",
        str(source),
        "--cases",
        str(cases),
        "--column",
        "case_id",
        "--column",
        "observed",
    ]
    result = CliRunner().invoke(app, [*args, "-o", str(report)])
    assert (
        result.exit_code == 5
        and json.loads(result.output)["error"]["details"][0]["passed"] is False
    )
    with report.open(newline="") as f:
        assert list(csv.reader(f)) == [
            ["case_id", "observed"],
            ["subtotal, low", "reject"],
        ]
    original = report.read_bytes()
    result = CliRunner().invoke(app, [*args, "-o", str(cases)])
    assert result.exit_code == 2 and json.loads(cases.read_text()) == [case]
    cases.write_text("[]")
    assert CliRunner().invoke(app, [*args, "-o", str(report)]).exit_code == 2
    assert report.read_bytes() == original


def test_export_selected_response_schemas_with_independent_local_definitions(tmp_path):
    from edsl import QuestionDistribution, QuestionNumericalRange

    window = QuestionNumericalRange(
        question_name="window", question_text="How long?", min_value=5, max_value=95
    )
    mix = QuestionDistribution(
        question_name="mix",
        question_text="How likely?",
        question_options=["On time", "Late"],
    )
    survey = Survey([window, mix, QuestionBudget.example()])
    source = tmp_path / "dispatch.ep"
    survey.git.save(source, sync_coop=False)
    original = source.read_bytes()
    runner = CliRunner()
    args = ["surveys", "response-schema", str(source)]
    all_schemas = json.loads(runner.invoke(app, args).output)["data"]["schemas"]
    assert list(all_schemas) == survey.question_names
    assert all("answer" in schema["required"] for schema in all_schemas.values())
    answer = all_schemas["window"]["properties"]["answer"]
    interval = all_schemas["window"]["$defs"][answer["$ref"].split("/")[-1]]
    assert interval["properties"]["min"]["minimum"] == 5
    assert interval["properties"]["max"]["maximum"] == 95
    target = tmp_path / "contracts.json"
    result = runner.invoke(app, [*args, "mix", "window", "-o", str(target)])
    assert result.exit_code == 0, result.output
    saved = json.loads(target.read_text())
    assert list(saved) == ["mix", "window"]
    assert saved == {n: all_schemas[n] for n in saved}
    assert saved["mix"]["properties"]["answer"]["required"] == ["On time", "Late"]
    for bad in [["unknown"], ["window", "window"]]:
        result = runner.invoke(app, [*args, *bad, "-o", str(target)])
        assert result.exit_code == 2 and json.loads(result.output)["status"] == "error"
        assert json.loads(target.read_text()) == saved
    assert source.read_bytes() == original


def test_response_schema_invalid_input_leaves_existing_report_intact(tmp_path):
    source = tmp_path / "bad.ep"
    source.write_bytes(b"not a survey package")
    target = tmp_path / "report.json"
    target.write_text("prior")
    result = CliRunner().invoke(
        app, ["surveys", "response-schema", str(source), "-o", str(target)]
    )
    assert result.exit_code and json.loads(result.output)["status"] == "error"
    assert target.read_text() == "prior"


def test_checkbox_checks_explain_advisory_counts(tmp_path):
    from edsl import QuestionCheckBox

    survey = Survey([QuestionCheckBox(question_name="sessions", question_text="Select two.",
                                      question_options=["A", "B", "C"], min_selections=2,
                                      max_selections=2)])
    data = survey.to_dict()
    data["questions"][0]["permissive"] = True
    path = tmp_path / "survey.json"
    path.write_text(json.dumps(data))
    cases = [
        {"question": "sessions", "answer": [], "expected": "reject"},
        {"question": "sessions", "answer": ["A", "B"]},
        {"question": "sessions", "answer": ["A", "B", "C"]},
        {"question": "sessions", "answer": ["Unknown"]},
    ]
    args = ["surveys", "check-answers", str(path), "--cases", "-"]
    result = CliRunner().invoke(app, args, input=json.dumps(cases))
    assert result.exit_code == 5, result.output
    checks = json.loads(result.output)["error"]["details"]
    assert [c["selection_count"] for c in checks] == [0, 2, 3, 1]
    assert [c["observed"] for c in checks] == ["accept", "accept", "accept", "reject"]
    for index in (0, 2):
        assert "permissive is true" in checks[index]["reason"]
    assert "reason" not in checks[1]
    assert "permissive is true" not in checks[3]["reason"]


def test_runtime_menus_bind_schemas_and_checks_without_editing_the_survey(tmp_path):
    from edsl import QuestionMultipleChoice, QuestionCheckBox

    survey = Survey([
        QuestionMultipleChoice(question_name="service", question_text="Which service?",
                               question_options="{{ scenario.services }}"),
        QuestionCheckBox(question_name="faults", question_text="Which faults?",
                         question_options=["{{ left }}", "{{ right }}"], use_code=True),
        QuestionMultipleChoice(question_name="fixed", question_text="Visit type?",
                               question_options=["Booked", "Walk-in"]),
    ])
    source, menus, contracts = [tmp_path / name for name in ("survey.ep", "menu.json", "contracts.json")]
    survey.git.save(source, sync_coop=False)
    before = source.read_bytes()
    for command in ("questions", "show"):
        detail = CliRunner().invoke(app, ["surveys", command, str(source)])
        assert detail.exit_code == 0, detail.output
        hint = json.loads(detail.output)["data"]["raw_reply_schemas"]
        assert hint["questions_requiring_displayed_options"] == ["service", "faults"]
        assert "--displayed-options" in hint["command_template"]
    menus.write_text(json.dumps({"service": ["07", "007", "Lift"], "faults": ["Hinge", "Bell"]}))
    contracts.write_text("previous export")
    runner = CliRunner()
    schema = ["surveys", "response-schema", str(source)]
    check = ["surveys", "check-answers", str(source), "--case",
             '{"question":"faults","answer":[2],"expected":"reject"}']
    for args in ([*schema, "service", "-o", str(contracts)], check):
        result = runner.invoke(app, args)
        assert result.exit_code == 5, result.output
        failure = json.loads(result.output)["error"]
        assert failure["code"] == "DISPLAYED_OPTIONS_REQUIRED"
        assert "--displayed-options" in failure["suggestion"]
    assert contracts.read_text() == "previous export"
    fixed = runner.invoke(app, [*schema, "fixed"])
    assert fixed.exit_code == 0, fixed.output
    flags = ["--displayed-options", str(menus)]
    result = runner.invoke(app, [*schema, *flags, "-o", str(contracts)])
    assert result.exit_code == 0, result.output
    data = json.loads(contracts.read_text())
    assert data["service"]["properties"]["answer"]["enum"] == ["07", "007", "Lift"]
    assert data["faults"]["properties"]["answer"]["items"]["enum"] == [0, 1]
    result = runner.invoke(app, [*check, *flags])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["checks"][0]["observed"] == "reject"
    original_menu = menus.read_bytes()
    assert runner.invoke(app, [*schema, *flags, "-o", str(menus)]).exit_code == 2
    assert menus.read_bytes() == original_menu
    menus.write_text('{"fixed":["Walk-in","Invented"]}')
    result = runner.invoke(app, [*schema, "fixed", *flags])
    assert result.exit_code == 5 and "outside its saved options" in result.output
    assert source.read_bytes() == before
