import pytest
from edsl import Survey
from edsl.interop.qsf import import_qsf
from edsl.questions.exceptions import QuestionAnswerValidationError
from tests.surveys.test_qsf_import import instrument


def source(n=7):
    data = instrument()
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(
        QuestionType="SS",
        Selector="TA",
        Category="Bars",
        Scale=f"Bar{n}",
        Choices={str(i): {"Display": i} for i in range(1, n + 1)},
        Validation={"Settings": {"ForceResponse": "RequestResponse"}},
    )
    return data, raw


@pytest.mark.parametrize("n", [5, 7, 9])
def test_numeric_bar(n):
    data, raw = source(n)
    url = "https://example.qualtrics.com/CP/Graphic.php?IM=IM_abc"
    raw["QuestionText"] = f'<p>Top</p><img src="{url}"><p>Bottom</p>'
    report = import_qsf(data)
    item = Survey.from_dict(report.survey.to_dict())["feedback"]
    assert item.question_text == f"Top\n![]({url})\nBottom"
    entry = report.humanize_schema["questions"]["feedback"]
    assert entry["format"] == dict(
        type="slider", min=1, max=n, step=1, grid_intervals=n - 1, appearance="bar"
    )
    assert entry["request_response"] and entry["optional"]
    for i in range(1, n + 1):
        assert item._validate_answer({"answer": i})["answer"] == i
    for bad in (0, 1.5, n + 1):
        with pytest.raises(QuestionAnswerValidationError):
            item._validate_answer({"answer": bad})


def test_embedded_bar_png():
    data, raw = source()
    encoded = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    raw["QuestionText"] = f'Position <img src="data:image/png;base64,{encoded}">'
    raw["Validation"]["Settings"]["ForceResponse"] = "ON"
    report = import_qsf(data)
    assert not report.humanize_schema["questions"]["feedback"]["optional"]
    (name,) = report.scenario_list[0].keys()
    assert report.scenario_list[0][name].base64_string == encoded
    assert "![]({{ scenario." + name + " }})" in report.survey["feedback"].question_text


@pytest.mark.parametrize(
    "change",
    [
        dict(Scale="Thermometer"),
        dict(Selector="TL"),
        dict(RecodeValues={"1": "100"}),
        dict(DefaultChoices={"1": True}),
        dict(QuestionText='<img src="https://example.org/x">'),
        dict(QuestionText='<img src="data:image/png;base64,QQ==">'),
        dict(Validation={"Settings": {"Type": "Custom"}}),
        dict(Scale="Bar9"),
        dict(Choices={str(i): {"Display": 8 - i} for i in range(1, 8)}),
    ],
)
def test_unrecognized_bars_require_review(change):
    data, raw = source()
    raw.update(change)
    result = import_qsf(data)
    assert "feedback" not in result.survey.question_names
    assert any(d.source_id == "QID2" and d.feature == "SS" for d in result.diagnostics)


@pytest.mark.parametrize("scale,appearance", [("TenGauge", "gauge"), ("Thermometer", "thermometer")])
@pytest.mark.parametrize("blank", [True, False])
def test_gauge_keeps_all_eleven_ticks_and_does_not_preselect_zero(scale, appearance, blank):
    data, raw = source()
    raw.update(
        Category="Gauges", Scale=scale,
        Choices=[{"Display": str(i) if i == 0 else i} for i in range(11)],
        QuestionText="<div><b>&nbsp;</b></div>" if blank else "Move the marker",
        Validation={"Settings": {"ForceResponse": "ON" if blank else "OFF"}},
    )
    report = import_qsf(data)
    item = Survey.from_dict(report.survey.to_dict())["feedback"]
    settings = report.humanize_schema["questions"]["feedback"]
    fmt = settings["format"]
    assert settings["optional"] is not blank
    assert fmt.get("show_prompt", True) is not blank
    assert fmt["appearance"] == appearance
    assert (fmt["min"], fmt["max"], fmt["step"]) == (0, 10, 1)
    assert "default_value" not in fmt
    assert item.question_text == (
        f"Select a value from 0 to 10 on the {appearance}." if blank else "Move the marker"
    )
    for value in range(11):
        assert item._validate_answer({"answer": value})["answer"] == value
    for invalid in (-1, 0.5, 11):
        with pytest.raises(QuestionAnswerValidationError):
            item._validate_answer({"answer": invalid})


@pytest.mark.parametrize("ticks", [range(10), range(1, 12), range(10, -1, -1)])
def test_gauge_does_not_guess_ticks(ticks):
    data, raw = source()
    raw.update(Category="Gauges", Scale="TenGauge", Choices=[{"Display": i} for i in ticks])
    assert "feedback" not in import_qsf(data).survey.question_names


@pytest.mark.parametrize("selector", ["TA", "TRight", "TL"])
def test_vertical_numeric_bar_preserves_orientation_and_prompt(selector):
    data, raw = source(9)
    url = "https://example.qualtrics.com/CP/Graphic.php?IM=IM_abc"
    raw.update(
        Direction="vertical", Selector=selector, RecodeValues={str(i): i for i in range(1, 10)},
        QuestionText=f'<img src="{url}" style="width: 72px; height: 126px;" />',
    )
    report = import_qsf(data)
    entry = report.humanize_schema["questions"]["feedback"]
    assert entry["format"] == dict(
        type="slider", min=1, max=9, step=1, grid_intervals=8, appearance="vertical_bar"
    )
    assert entry["request_response"]
    if selector != "TA":
        css = report.humanize_schema["survey"]["custom_css"]
        assert '[data-question-name="feedback"] .edsl-numerical-question' in css
        assert "width: 72px; height: 126px;" in css
        assert ("order: -1" in css) == (selector == "TRight")


def test_vertical_direction_from_both_numeric_endpoints():
    data, raw = source(9)
    raw.update(Scale="Bar9Text", QuestionText="At the <b>top</b> (9) and bottom (1).")
    report = import_qsf(data)
    assert report.slider_settings["feedback"]["format"]["appearance"] == "vertical_bar"


@pytest.mark.parametrize("change", [
    dict(Scale="Bar9Text", QuestionText="At the top (9)."),
    dict(Scale="Bar9Text", QuestionText="Top (1), bottom (9)."),
    dict(Direction="unknown"),
    dict(Direction="vertical", RecodeValues={"1": 1}),
    dict(Direction="vertical", RecodeValues={str(i): 10 - i for i in range(1, 10)}),
    dict(Direction="vertical", Scale="Bar9Text_Legos", Choices=[{"Display": i} for i in range(1, 12)]),
    dict(Direction="vertical", Choices=[{"Display": i} for i in range(11)]),
])
def test_ambiguous_bars_stay_unmapped(change):
    data, raw = source(9)
    raw.update(change)
    assert "feedback" not in import_qsf(data).survey.question_names


@pytest.mark.parametrize("appearance", ["stacked_bar", "vertical_bar"])
def test_bar_schema(appearance):
    from edsl.coop.coop_humanize_schema import NumericalFormatSliderSchema

    fmt = dict(appearance=appearance, min=0, max=10, step=1)
    assert NumericalFormatSliderSchema(**fmt).default_value is None
    for invalid in [
        dict(step=.5), dict(max=1.5), dict(max=13), dict(min=float("-inf")),
        dict(grid_intervals=8), dict(labels=["Low"]), dict(initial_position=3),
    ]:
        with pytest.raises(ValueError):
            NumericalFormatSliderSchema(**{**fmt, **invalid})


def test_cli_vertical_ratings(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    data, raw = source()
    raw.update(Scale="Bar9Text_Legos", Direction="vertical",
               Choices=[{"Display": i} for i in range(11)])
    path = tmp_path / "rating.qsf"
    path.write_text(json.dumps(data))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--output", str(tmp_path / "rating.ep"),
    ])
    assert result.exit_code == 0, result.output
    summary = json.loads(result.output)["data"]
    assert summary["vertical_ratings"]["feedback"] == dict(appearance="stacked_bar", min=0, max=10)
    guide = CliRunner().invoke(app, summary["vertical_rating_guide"].split()[1:])
    assert guide.exit_code == 0 and "max_decimal_places=0" in guide.output


@pytest.mark.parametrize("scale,labels", [
    ("GradingScale", ["F", "D", "C", "B", "A"]),
    ("GradingScalePlusMinus", "F D- D D+ C- C C+ B- B B+ A- A A+".split()),
])
def test_grade_labels_preserve_numeric_codes_and_submitted_choices(scale, labels):
    from edsl.coop.coop_humanize_schema import NumericalFormatSliderSchema

    data, raw = source(len(labels))
    raw.update(Category="Gauges", Scale=scale,
               QuestionText="Grade for ${q://QID1/ChoiceGroup/SelectedChoices}?")
    report = import_qsf(data)
    item = Survey.from_dict(report.survey.to_dict())["feedback"]
    assert item.scale_labels == labels
    assert item.render({"consent": {"answer": "Oui"}}).question_text == "Grade for Oui?"
    entry = report.humanize_schema["questions"]["feedback"]
    assert entry["request_response"] and entry["optional"]
    slider = NumericalFormatSliderSchema(**entry["format"])
    assert slider.use_value_labels and slider.labels == labels
    for i in range(1, len(labels) + 1):
        assert item._validate_answer({"answer": i})["answer"] == i
    for invalid in (0, 1.5, len(labels) + 1, "B"):
        with pytest.raises(QuestionAnswerValidationError):
            item._validate_answer({"answer": invalid})


@pytest.mark.parametrize("changes", [
    {"labels": ["one"]}, {"labels": ["one", "one"]}, {"labels": ["one", " "]},
    {"labels": [["one"], "two"]}, {"step": 0.5}, {"show_value": False},
    {"tick_values": [1, 2], "grid_intervals": 1}, {"appearance": "bar"},
])
def test_value_labels_require_one_plain_label_per_code(changes):
    from edsl.coop.coop_humanize_schema import NumericalFormatSliderSchema
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        NumericalFormatSliderSchema(**(dict(min=1, max=2, labels=["one", "two"],
                                           use_value_labels=True) | changes))


@pytest.mark.parametrize("changes", [
    {"Scale": "GradingScalePlusMinus"}, {"QuestionText": "{{ consent.answer }}"},
    {"QuestionText": "${q://QID88/ChoiceGroup/SelectedChoices}"},
    {"Direction": "vertical"}, {"RecodeValues": {"1": "5"}},
])
def test_ambiguous_grade_prompts_and_codes_remain_in_review(changes):
    data, raw = source(5)
    raw.update(Category="Gauges", Scale="GradingScale")
    raw.update(changes)
    assert "feedback" not in import_qsf(data).survey.question_names


def test_cli_grade_codes_and_guide(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    data, raw = source(5)
    raw.update(Category="Gauges", Scale="GradingScale")
    path = tmp_path / "grades.qsf"
    path.write_text(json.dumps(data))
    runner = CliRunner()
    result = runner.invoke(app, [
        "surveys", "import-qsf", str(path), "--output", str(tmp_path / "grades.ep"),
    ])
    assert result.exit_code == 0, result.output
    summary = json.loads(result.output)["data"]
    assert summary["slider_value_labels"]["feedback"] == dict(zip("12345", "FDCBA"))
    guide = runner.invoke(app, summary["slider_value_guide"].split()[1:])
    assert guide.exit_code == 0 and "use_value_labels" in guide.output


def test_deleted_bar_keeps_all_exported_ticks_and_flags_scale_conflict():
    data, raw = source(9)
    raw.update(Choices=[{"Display": i} for i in range(11)])
    assert "feedback" not in import_qsf(data).survey.question_names
    block = data["SurveyElements"][2]["Payload"][0]
    block["Type"] = "Trash"
    data["SurveyElements"][3]["Payload"]["Flow"] = []
    archive = import_qsf(data, include_archived_questions=True).archived_questions
    row, = [r for r in archive.questions if r["qid"] == "QID2"]
    assert row["deleted_rating"] == {"scale": "Bar9", "ticks": raw["Choices"]}
    name, = row["edsl_names"]
    assert (archive.survey[name].min_value, archive.survey[name].max_value) == (0, 10)
    assert any(d.feature == "GraphicRating" for d in archive.diagnostics)
