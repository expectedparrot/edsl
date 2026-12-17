import csv
import json

import pytest
from click.testing import CliRunner

from edsl import Results
from edsl.__main__ import app


def results_data(rows, weights=None):
    data = Results.example().to_dict()
    records = []
    for idx, (group, value) in enumerate(rows):
        row = dict(data["data"][0])
        row["scenario"] = {**row["scenario"], "site": group}
        if weights is not None:
            row["scenario"]["w"] = weights[idx]
        row["answer"] = {"choice": value}
        records.append(row)
    data["data"] = records
    return data


def saved(tmp_path, rows, weights=None):
    path = tmp_path / "study.ep"
    Results.from_dict(results_data(rows, weights)).git.save(path)
    return path


def run(path, *args, success=True):
    result = CliRunner().invoke(
        app,
        ["results", "rate", str(path), "--column", "answer.choice", *map(str, args)],
    )
    assert (result.exit_code == 0) == success, result.output
    return json.loads(result.output)


def test_csv_rates_include_unanswered_and_preserve_codes(tmp_path):
    path = saved(
        tmp_path, [("01", None), ("1", "No"), ("07", "Yes"), ("07", "No"), ("07", None)]
    )
    out = tmp_path / "report.csv"
    original = path.read_bytes()
    receipt = run(
        path, "--value", "Yes", "--group-by", "scenario.site", "--output", out
    )["data"]
    assert receipt["group_count"] == 3
    assert receipt["columns"] == ["scenario.site", "total", "answered", "matched", "percent"]
    assert "--report-column scenario.site" in receipt["column_help"]
    with out.open(newline="") as source:
        assert list(csv.reader(source)) == [
            ["scenario.site", "total", "answered", "matched", "percent"],
            ["01", "1", "0", "0", ""],
            ["1", "1", "1", "0", "0.0"],
            ["07", "3", "2", "1", "50.0"],
        ]
    assert path.read_bytes() == original
    previous = out.read_bytes()
    result = run(
        path, "--value", "Yes", "--group-by", "scenario.oops", "-o", out, success=False
    )
    assert (
        "scenario.oops" in result["error"]["message"] and out.read_bytes() == previous
    )


@pytest.mark.parametrize(
    ("flags", "matched"),
    [(("--value", "01"), 1), (("--value-json", "1"), 2), (("--value-json", "true"), 1)],
)
def test_checkbox_duplicates_nulls_and_value_types(tmp_path, flags, matched):
    path = saved(
        tmp_path, [("A", [1, 1]), ("A", ["01", True]), ("A", None), ("A", []), ("A", 1)]
    )
    (row,) = run(path, *flags)["data"]["rows"]
    assert row == {
        "total": 5,
        "answered": 4,
        "matched": matched,
        "percent": 25 * matched,
    }
    assert (
        run(
            path,
            *flags,
            "--filter",
            "scenario.site == 'absent'",
            "--group-by",
            "scenario.site"
        )["data"]["rows"]
        == []
    )


def test_results_discovery_includes_rates():
    runner = CliRunner()
    inventory = runner.invoke(app, ["results"])
    assert "rate" in json.loads(inventory.output)["data"]["commands"]
    help_text = runner.invoke(app, ["results", "--help"]).output
    assert "ep results rate results.ep" in help_text


def test_select_and_label_report_columns(tmp_path):
    path = saved(tmp_path, [("01", None), ("02", "Yes")])
    out = tmp_path / "rates.csv"
    args = ("--value", "Yes", "--group-by", "scenario.site", "--output", out)
    run(
        path,
        *args,
        "--report-column",
        "percent",
        "Yes (%)",
        "--report-column",
        "scenario.site",
        "Site code"
    )
    with out.open(newline="") as f:
        assert list(csv.reader(f)) == [
            ["Yes (%)", "Site code"],
            ["", "01"],
            ["100.0", "02"],
        ]
    before = out.read_bytes()
    run(path, *args, "--report-column", "oops", "Site", success=False)
    run(
        path,
        *args,
        "--report-column",
        "percent",
        "Same",
        "--report-column",
        "answered",
        "Same",
        success=False
    )
    assert out.read_bytes() == before


def test_nonfinite_target_cannot_produce_invalid_json(tmp_path):
    path = saved(tmp_path, [("1", 1)])
    for value in ("NaN", "1e999"):
        assert (
            run(path, "--value-json", value, success=False)["error"]["code"]
            == "USAGE_ERROR"
        )


def test_weighted_checkbox_rates_preserve_raw_counts_and_empty_groups(tmp_path):
    path = saved(
        tmp_path,
        [
            ("01", ["A", "A"]),
            ("01", []),
            ("01", None),
            ("01", ["B"]),
            ("02", ["A"]),
            ("03", None),
            ("04", []),
        ],
        weights=["1.5", 0.5, None, 0, 0, None, 2],
    )
    args = ("--value", "A", "--group-by", "scenario.site", "--weight", "scenario.w")
    data = run(path, *args)["data"]
    assert data["weight"] == "scenario.w"
    assert [
        (
            r["total"],
            r["answered"],
            r["matched"],
            r["answered_weight"],
            r["matched_weight"],
            r["percent"],
        )
        for r in data["rows"]
    ] == [
        (4, 3, 1, 2, 1.5, 75),
        (1, 1, 1, 0, 0, None),
        (1, 0, 0, 0, 0, None),
        (1, 1, 0, 2, 0, 0),
    ]
    out = tmp_path / "weighted.csv"
    run(
        path,
        *args,
        "-o",
        out,
        "--report-column",
        "answered_weight",
        "Base",
        "--report-column",
        "percent",
        "Share"
    )
    assert out.read_text().splitlines() == [
        "Base,Share",
        "2.0,75.0",
        "0.0,",
        "0.0,",
        "2.0,0.0",
    ]


@pytest.mark.parametrize("bad", [None, True, -1, " ", "bad", "NaN", "1e500", [], {}])
def test_weight_validation_respects_filter_and_preserves_output(tmp_path, bad):
    path = saved(tmp_path, [("A", "Yes"), ("B", "No")], weights=[1, bad])
    args = ("--value", "Yes", "--weight", "scenario.w")
    out = tmp_path / "prior.csv"
    out.write_text("previous report")
    error = run(path, *args, "-o", out, success=False)["error"]
    assert error["code"] == "VALIDATION_ERROR" and "scenario.w" in error["message"]
    assert "row 2" in error["message"]
    assert out.read_text() == "previous report"
    (row,) = run(path, *args, "--filter", "scenario.site == 'A'")["data"]["rows"]
    assert row["percent"] == 100


def test_weighted_rate_handles_very_large_weights(tmp_path):
    path = saved(tmp_path, [("A", "Yes"), ("A", "No")], weights=[1e308, 1e308])
    args = ("--value", "Yes", "--weight", "scenario.w")
    error = run(path, *args, success=False)["error"]
    assert "range" in error["message"]
    (row,) = run(path, *args, "--filter", "answer.choice == 'Yes'")["data"]["rows"]
    assert row["percent"] == 100


def test_missing_rate_target_links_to_exact_overall_counts(tmp_path):
    import shlex

    path = saved(tmp_path, [("01", "Yes")]).rename(tmp_path / "this study.ep")
    error = run(path, "--group-by", "scenario.site", success=False)["error"]
    assert error["code"] == "USAGE_ERROR"
    assert "--value LABEL" in error["suggestion"]
    prefix, command = error["suggestion"].split("run ")
    assert "overall" in prefix
    args = shlex.split(command.removesuffix("."))
    assert args == ["ep", "results", "review", str(path), "--column", "answer.choice"]
    review = CliRunner().invoke(app, args[1:])
    assert json.loads(review.output)["data"]["answer_distributions"][0]["unique"] == 1
    for flags in (("--filter", "scenario.site == '01'"), ("--weight", "scenario.w")):
        assert (
            "results review"
            not in run(path, *flags, success=False)["error"]["suggestion"]
        )


def test_repeated_rate_targets_share_the_base_and_keep_zero_cells(tmp_path):
    path = saved(tmp_path, [("01", ["A", "A", "B"]), ("01", []), ("01", None),
                            ("02", None)], weights=[3, 1, None, None])
    args = ["--group-by", "scenario.site", "--value", "B", "--value", "A",
            "--value", "C", "--weight", "scenario.w"]
    data = run(path, *args)["data"]
    assert data["group_count"] == 2 and data["values"] == ["B", "A", "C"]
    assert [(r["scenario.site"], r["value"], r["answered"], r["matched"], r["percent"])
            for r in data["rows"]] == [
        ("01", "B", 2, 1, 75), ("01", "A", 2, 1, 75), ("01", "C", 2, 0, 0),
        ("02", "B", 0, 0, None), ("02", "A", 0, 0, None), ("02", "C", 0, 0, None)]
    dest = tmp_path / "options.csv"
    receipt = run(path, *args, "-o", dest, "--report-column", "value", "Improvement",
                  "--report-column", "percent", "Percent")["data"]
    assert (receipt["row_count"], receipt["result_rows"], receipt["answered_rows"]) == (6, 4, 2)
    assert dest.read_text().splitlines() == ["Improvement,Percent", "B,75.0", "A,75.0",
                                            "C,0.0", "B,", "A,", "C,"]


def test_repeated_typed_targets_distinguish_boolean_and_number(tmp_path):
    path = saved(tmp_path, [("a", [1]), ("b", ["1"]), ("c", [True]), ("d", [True, True])])
    rows = run(path, "--value-json", "1", "--value-json", "true", "--value-json", '"1"')["data"]["rows"]
    assert [(r["value"], r["matched"]) for r in rows] == [(1, 1), (True, 2), ("1", 1)]
    assert run(path, "--value-json", "1", "--value-json", "1.0", success=False)["error"]["code"] == "USAGE_ERROR"


def with_survey(tmp_path, question, rows):
    from edsl import Survey

    data = results_data(rows)
    data["survey"] = Survey([question]).to_dict()
    target = tmp_path / "with-survey.json"
    target.write_text(json.dumps(data))
    return target


def test_all_options_follow_saved_checkbox_even_if_nobody_chose_an_option(tmp_path):
    from edsl import QuestionCheckBox

    def questionnaire(options):
        return QuestionCheckBox(question_name="choice", question_text="Pick any.",
                                question_options=options, min_selections=0)

    out = tmp_path / "report.csv"
    args = ["--all-options", "--group-by", "scenario.site", "-o", out]
    records = [("A", ["Books"]), ("A", []), ("A", None), ("B", None)]
    for options in (["Books", "Print"], ["Books", "Scan", "Study"]):
        path = with_survey(tmp_path, questionnaire(options), records)
        receipt = run(path, *args)["data"]
        assert receipt["values"] == options
        assert receipt["result_rows"] == 4 and receipt["answered_rows"] == 2
        with out.open(newline="") as source:
            rows = list(csv.DictReader(source))
        assert [r["value"] for r in rows] == options * 2
        assert [r["percent"] for r in rows] == ["50.0"] + ["0.0"] * (len(options) - 1) + [""] * len(options)
    assert run(path, *args, "--value", "Books", success=False)["error"]["code"] == "USAGE_ERROR"


def test_all_options_reject_dynamic_menu_and_answers_outside_saved_choices(tmp_path):
    from edsl import QuestionMultipleChoice

    destination = tmp_path / "keep.csv"
    destination.write_text("previous")
    for options, message in [
        ("{{ scenario.menu }}", "no fixed list"),
        (["{{ scenario.label }}", "Y"], "templated"),
        (["X", "Y"], "outside the saved options"),
    ]:
        question = QuestionMultipleChoice(question_name="choice", question_text="Choose.",
                                          question_options=options)
        path = with_survey(tmp_path, question, [("A", "Unexpected")])
        issue = run(path, "--all-options", "-o", destination, success=False)["error"]
        assert issue["code"] == "VALIDATION_ERROR" and message in issue["message"]
        assert destination.read_text() == "previous"


def test_all_options_preserves_numeric_scale_values_and_filtered_base(tmp_path):
    from edsl import QuestionLinearScale

    question = QuestionLinearScale(question_name="choice", question_text="Rate it.",
                                   question_options=[0, 1, 2])
    path = with_survey(tmp_path, question, [("A", 0), ("A", 2), ("B", 1)])
    data = run(path, "--all-options", "--filter", "scenario.site == 'A'")["data"]
    assert data["values"] == [0, 1, 2]
    assert [r["percent"] for r in data["rows"]] == [50, 0, 50]


def test_among_offered_requires_display_answer_and_menu(tmp_path):
    from edsl import QuestionCheckBox, Survey

    question = QuestionCheckBox(question_name="choice", question_text="Pick any.",
                                question_options=["Handle", "Wheel", "Strap"])
    cases = [
        (["Handle"], ["Handle", "Wheel"], True, 2),
        ([], ["Handle"], True, 3),
        (["Wheel"], ["Wheel"], True, 2),
        (["Strap"], None, True, None),
        ([], ["Wheel"], False, None),
        (None, ["Wheel"], True, None),
        (["Strap"], ["Strap"], None, None),
    ]
    data = results_data([("A", answer) for answer, *_ in cases], weights=[c[3] for c in cases])
    data["survey"] = Survey([question]).to_dict()
    for idx, (row, (_, menu, shown, _)) in enumerate(zip(data["data"], cases)):
        row["raw_model_response"] = {"choice_question_presented": True}
        row["randomization"] = {"exposure_events": {"choice": {"presented": shown}},
                                "presented_options": {"choice": menu}}
        if idx == 1:
            # Legacy display flag, and per-prompt attributes from the model runner.
            row["randomization"] = {}
            row["question_to_attributes"] = {"choice": {
                "question_options": menu, "presentation": {"version": 1, "source": "prompt"}}}
    path = tmp_path / "records.json"
    path.write_text(json.dumps(data))
    import shlex
    inspection = CliRunner().invoke(app, ["inspect", str(path)])
    assert inspection.exit_code == 0, inspection.output
    command = json.loads(inspection.output)["data"]["commands"]["choice_rates_among_offered"]
    preview = CliRunner().invoke(app, shlex.split(command)[1:])
    assert preview.exit_code == 0 and json.loads(preview.output)["data"]["eligible_rows"] == 3
    args = ["--all-options", "--among-offered", "--weight", "scenario.w", "--group-by", "scenario.site"]
    receipt = run(path, *args)["data"]
    assert (receipt["eligible_rows"], receipt["excluded_rows"]) == (3, 4)
    assert [(r["offered"], r["matched"], r["offered_weight"], r["percent"]) for r in receipt["rows"]] == [
        (2, 1, 5, 40), (2, 1, 4, 50), (0, 0, 0, None)]
    out = tmp_path / "demand.csv"
    receipt = run(path, *args, "-o", out, "--report-column", "offered", "Offered",
                  "--report-column", "matched", "Chosen")["data"]
    assert "eligible" not in receipt["columns"]
    assert receipt["eligible_rows"] == 3 and out.read_text().splitlines() == ["Offered,Chosen", "2,1", "2,1", "0,0"]
    original = out.read_bytes()
    data["data"][0]["answer"]["choice"] = ["Strap"]
    path.write_text(json.dumps(data))
    assert "outside its recorded menu" in run(path, *args, "-o", out, success=False)["error"]["message"]
    assert out.read_bytes() == original


def test_filtered_denominator_counts_skips_after_filtering(tmp_path):
    path = saved(tmp_path, [("A", "Yes"), ("A", None), ("B", None), ("excluded", "Yes")])
    args = ("--value", "Yes", "--value", "No", "--group-by", "scenario.site",
            "--filter", "scenario.site != 'excluded'")
    filtered = run(path, *args, "--denominator", "filtered")["data"]
    assert filtered["denominator"] == "filtered"
    assert [(r["total"], r["answered"], r["matched"], r["percent"]) for r in filtered["rows"]] == [
        (2, 1, 1, 50.0), (2, 1, 0, 0.0), (1, 0, 0, 0.0), (1, 0, 0, 0.0)
    ]
    default = run(path, *args)["data"]
    assert run(path, *args, "--denominator", "answered")["data"] == default
    assert [r["percent"] for r in default["rows"]] == [100.0, 0.0, None, None]


def test_filtered_weight_uses_every_retained_row(tmp_path):
    path = saved(tmp_path, [("A", ["X"]), ("A", []), ("A", None), ("B", None)],
                 weights=[2, 1, 5, 0])
    args = ("--weight", "scenario.w", "--denominator", "filtered", "--value", "X",
            "--group-by", "scenario.site")
    a, b = run(path, *args)["data"]["rows"]
    assert (a["total"], a["answered"], a["total_weight"], a["matched_weight"], a["percent"]) == (3, 2, 8, 2, 25)
    assert b["total_weight"] == 0 and b["percent"] is None
    out = tmp_path / "table.csv"
    receipt = run(path, *args, "-o", out, "--report-column", "total_weight", "Base",
                  "--report-column", "percent", "Share")["data"]
    assert receipt["denominator"] == "filtered"
    with out.open(newline="") as stream:
        assert list(csv.reader(stream)) == [["Base", "Share"], ["8.0", "25.0"], ["0.0", ""]]


def test_filtered_weight_validation_and_conflicting_denominators(tmp_path):
    path = saved(tmp_path, [("A", "Yes"), ("B", None)], weights=[2, None])
    args = ("--value", "Yes", "--weight", "scenario.w")
    out = tmp_path / "keep.csv"
    out.write_text("original")
    result = run(path, *args, "-o", out, "--denominator", "filtered", success=False)
    assert result["error"]["code"] == "VALIDATION_ERROR" and "row 2" in result["error"]["message"]
    assert out.read_text() == "original"
    assert run(path, *args, "--denominator", "filtered", "--filter", "scenario.site == 'A'")["data"]["rows"][0]["percent"] == 100
    assert run(path, *args)["data"]["rows"][0]["percent"] == 100
    for mode in ("filtered", "answered"):
        assert run(path, *args, "--among-offered", "--denominator", mode, success=False)["error"]["code"] == "USAGE_ERROR"


@pytest.mark.parametrize("shown", [None, False, True])
def test_captured_model_menu_without_display_flags(tmp_path, shown):
    from edsl import QuestionMultipleChoice, Survey

    question = QuestionMultipleChoice(question_name="choice", question_text="Choose", question_options=["A", "B"])
    data = results_data([("site", "A")])
    data["survey"] = Survey([question]).to_dict()
    row = data["data"][0]
    row["raw_model_response"] = {} if shown is None else {"choice_question_presented": shown}
    row["randomization"] = {}
    row["question_to_attributes"] = {"choice": {"question_options": ["A", "B"],
        "presentation": {"version": 1, "source": "prompt"}}}
    path = tmp_path / "downloaded.json"
    path.write_text(json.dumps(data))
    report = run(path, "--all-options", "--among-offered")["data"]
    assert report["eligible_rows"] == (0 if shown is False else 1)
    assert [r["offered"] for r in report["rows"]] == ([0, 0] if shown is False else [1, 1])


@pytest.mark.parametrize("checkbox", [False, True])
@pytest.mark.parametrize("among_offered", [False, True])
def test_coded_numeric_choices_use_saved_answer_representation(tmp_path, checkbox, among_offered):
    from edsl import QuestionCheckBox, QuestionMultipleChoice

    cls = QuestionCheckBox if checkbox else QuestionMultipleChoice
    question = cls(question_name="choice", question_text="Choose", question_options=[1, 2], use_code=True)
    answer = question._translate_answer_code_to_answer([0] if checkbox else 0)
    assert answer == (["1"] if checkbox else "1")
    path = with_survey(tmp_path, question, [("site", answer)])
    data = json.loads(path.read_text())
    data["data"][0]["question_to_attributes"] = {"choice": {
        "question_options": [1, 2], "presentation": {"version": 1, "source": "prompt"}}}
    data["data"][0]["raw_model_response"] = {"choice_question_presented": True}
    path.write_text(json.dumps(data))
    args = ["--all-options", *(["--among-offered"] if among_offered else [])]
    report = run(path, *args)["data"]
    assert report["values"] == [1, 2]
    assert [row["matched"] for row in report["rows"]] == [1, 0]
    assert [row["percent"] for row in report["rows"]] == [100, 0]


def test_historical_inspection_omits_current_revision_rate_command(tmp_path):
    from edsl import QuestionMultipleChoice

    question = QuestionMultipleChoice(question_name="choice", question_text="Choose", question_options=["A", "B"])
    source = with_survey(tmp_path, question, [("site", "A")])
    data = json.loads(source.read_text())
    data["data"][0]["raw_model_response"] = {"choice_question_presented": True}
    data["data"][0]["randomization"] = {"presented_options": {"choice": ["A", "B"]}}
    path = tmp_path / "history.ep"
    results = Results.from_dict(data)
    results.git.save(path, sync_coop=False)
    results[0].answer["choice"] = "B"
    results.git.save(path, sync_coop=False, allow_new_commit=True)
    result = CliRunner().invoke(app, ["inspect", str(path), "--ref", "HEAD~1"])
    assert result.exit_code == 0, result.output
    assert "choice_rates_among_offered" not in json.loads(result.output)["data"]["commands"]
