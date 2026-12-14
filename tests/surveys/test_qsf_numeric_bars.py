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
