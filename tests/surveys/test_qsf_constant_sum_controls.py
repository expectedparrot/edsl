"""Constant Sum controls must respect the active input type and validation."""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.interop.qsf import import_qsf
from edsl.questions.exceptions import QuestionAnswerValidationError
from tests.surveys.test_qsf_display_graphics import DETAIL, rasters
from tests.surveys.test_qsf_numeric_rows import numbers
from tests.test_cli_qsf import invoke


def scales(selector="HBAR"):
    data = numbers()
    raw = data["SurveyElements"][0]["Payload"]
    raw.pop("SubSelector")
    raw.pop("ClarifyingSymbol")
    raw.update(
        Selector=selector, ClarifyingSymbolType="None",
        Validation={"Settings": {"Type": "None", "EnforceRange": None}},
        Configuration={"CSSliderMin": 0, "CSSliderMax": 100, "NumDecimals": "0",
                       "CustomStart": True, "SliderStartPositions": {"7": 0.3, "2": 0.41}},
    )
    return data, raw


@pytest.mark.parametrize("selector", ["HBAR", "HSLIDER"])
def test_untotalled_scales_retain_position_and_identity(selector):
    data, _ = scales(selector)
    original = deepcopy(data)
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    validate_humanize_schema(survey, report.humanize_schema)
    assert data == original
    assert survey.next_group(answers={})["question_names"] == ["trips_7", "trips_2"]
    for key, position in (("7", 30), ("2", 41)):
        name = report.questions[0]["independent_scales"][key]
        fmt = report.humanize_schema["questions"][name]["format"]
        assert fmt["initial_position"] == position and "default_value" not in fmt
        assert (fmt.get("appearance") == "bar") == (selector == "HBAR")
        model = survey[name].create_response_model()
        assert model(answer=90).answer == 90
        with pytest.raises(QuestionAnswerValidationError):
            model(answer=101)


def test_scale_cli_and_disabled_handle(tmp_path):
    data, raw = scales()
    raw["Configuration"]["CustomStart"] = False
    path = tmp_path / "bars.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "bars.ep")
    assert result.exit_code == 0, result.output
    entry, = receipt["data"]["independent_scales"]
    assert entry["rows"] == {"7": "trips_7", "2": "trips_2"}
    assert "initial_position" not in import_qsf(data).slider_settings["trips_7"]["format"]


@pytest.mark.parametrize("change", [
    {"Validation": {"Settings": {"Type": "CustomValidation"}}},
    {"Validation": {"Settings": {"Type": "ChoicesTotal", "ChoiceTotal": "5, 100"}}},
    {"ChoiceOrder": [2, 2]}, {"ChoiceDisplayLogic": {"7": "conditional"}},
    {"Configuration": {"CustomStart": True, "CSSliderMin": 0, "CSSliderMax": 10}},
])
def test_cannot_drop_a_total_or_condition(change):
    data, raw = scales()
    raw.update(change)
    assert not import_qsf(data).questions[0]["edsl_names"]


def test_single_box_keeps_the_stimulus_and_active_range(rasters):
    data = numbers(layout="HR", bounded=True)
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(Choices={"7": {"Display": "Bus"}}, ChoiceOrder=["7"],
               QuestionText="<strong>Estimate travel time</strong>" + DETAIL)
    raw["Configuration"]["SliderStartPositions"] = {"7": 0.5}
    assert not import_qsf(data).questions[0]["edsl_names"]
    report = import_qsf(data, graphics=rasters)
    settings = report.humanize_schema["questions"]["trips"]
    picture = settings["prompt_content"][-1]
    assert picture["tag"] == "img" and picture["width"] == 30
    assert settings["format"]["heading"] == "" and settings["format"]["suffix"] == "minutes"
    assert report.scenario_list[0][picture["field"]].base64_string == rasters["IM_detail", ""].base64_string
    assert picture["field"] in report.survey["trips"].question_text
    validate_humanize_schema(report.survey, report.humanize_schema)
    model = report.survey["trips"].create_response_model()
    with pytest.raises(QuestionAnswerValidationError):
        model(answer=91)


def test_text_budget_with_spacer_keeps_total_and_no_default():
    data = numbers(layout="VRTL", bounded=True)
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(QuestionText="&nbsp;", ClarifyingSymbol="%", Configuration={
        "CSSliderMin": 0, "CSSliderMax": 100, "GridLines": 10, "NumDecimals": 0,
        "SliderStartPositions": {"2": 0.45, "7": 0.55},
    })
    raw["Validation"]["Settings"]["Type"] = "ChoicesTotal"
    budget = import_qsf(data).survey["trips"]
    assert budget.question_type == "budget" and "100" in budget.question_text
    assert budget.question_options == ["Bus", "Train"]
    model = budget.create_response_model()
    assert model(answer=[45, 55]).answer == [45, 55]
    with pytest.raises(QuestionAnswerValidationError):
        model(answer=[60, 60])
    raw["Configuration"]["CSSliderMin"] = 1
    bounded = import_qsf(data).survey["trips"].create_response_model()
    with pytest.raises(ValueError):
        bounded(answer=[0, 100])
    assert bounded(answer=[1, 99]).answer == [1, 99]


def ambiguous_scales(selector="HBAR"):
    data, raw = scales(selector)
    data["SurveyEntry"]["SurveyID"] = "SV_scales"
    raw["Validation"]["Settings"] = {"Type": "ChoicesTotal", "ChoiceTotal": "50, 100"}
    raw["QuestionText"] = "Estimate ${q://QIDother/QuestionText} twice ${q://QIDother/QuestionText}"
    return data


def evidence(path, *, field="QIDtrips_7", last="55"):
    import csv

    with path.open("w", newline="") as stream:
        csv.writer(stream).writerows([
            ["trips_2", "Respondent", "trips_7"],
            ["Train", "Name", "Bus"],
            [json.dumps({"ImportId": k}) for k in ("QIDtrips_2", "Name", field)],
            [25, "Private example", 25], [60, "Private example", 40],
            [75, "Private example", last], ["", "Private example", 30],
        ])
    return path


@pytest.mark.parametrize("selector", ["HBAR", "HSLIDER"])
def test_total_evidence_never_changes_constraints(tmp_path, selector):
    data = ambiguous_scales(selector)
    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(data))
    table = evidence(tmp_path / "local.csv")
    draft = import_qsf(data, scale_total_evidence=table)
    assert draft.scale_total_evidence == {
        "QIDtrips": dict(complete=3, incomplete=1, matching={"50": 1, "100": 1}, other=1)
    }
    assert not draft.questions[0]["edsl_names"]
    assert any(d.feature == "AmbiguousScaleTotal" for d in draft.diagnostics)
    _, receipt = invoke(path, tmp_path / "draft.ep", "--scale-total-evidence", str(table))
    assert receipt["data"]["scale_total_evidence"] == draft.scale_total_evidence
    assert "Private example" not in json.dumps(receipt)
    mapping = receipt["data"]["scale_totals"]
    assert mapping == draft.scale_totals
    assert mapping["QIDtrips"]["independent"] is None
    mapping["QIDtrips"]["independent"] = True
    confirmed = tmp_path / "confirmed.json"
    confirmed.write_text(json.dumps(mapping))
    target = tmp_path / "confirmed.ep"
    result, receipt = invoke(path, target, "--scale-totals", str(confirmed))
    assert result.exit_code == 0, result.output
    assert receipt["data"]["scale_totals"] == mapping
    report = import_qsf(data, scale_totals=mapping)
    assert report.source.questions[0].raw_text == data["SurveyElements"][0]["Payload"]["QuestionText"]
    assert data == ambiguous_scales(selector)
    for saved in (Survey.git.load(target, sync_coop=False), Survey.from_qsf(data, scale_totals=mapping)):
        validate_humanize_schema(saved, report.humanize_schema)
        assert saved.question_names[:2] == ["trips_7", "trips_2"]
        for name in saved.question_names[:2]:
            assert "Estimate other twice other" in saved[name].question_text
            assert saved[name].create_response_model()(answer=99).answer == 99


@pytest.mark.parametrize("change", ["swapped", "wrong_id", "text", "range"])
def test_total_evidence_rejects_inconsistent_rows(tmp_path, change):
    table = evidence(tmp_path / "data.csv", field={"swapped": "QIDtrips_2", "wrong_id": "QIDx_7"}.get(
        change, "QIDtrips_7"), last={"text": "missing", "range": "101"}.get(change, "55"))
    with pytest.raises(ValueError, match="QIDtrips"):
        import_qsf(ambiguous_scales(), scale_total_evidence=table)


@pytest.mark.parametrize("case", [
    "unconfirmed", "number", "different", "value", "prompt", "source", "valid", "missing", "duplicate",
])
def test_confirmed_total_requires_same_question_and_copied_text(case):
    data = ambiguous_scales()
    mapping = import_qsf(data).scale_totals
    mapping["QIDtrips"]["independent"] = {"unconfirmed": None, "number": 1}.get(case, True)
    elements = data["SurveyElements"]
    raw = elements[0]["Payload"]
    if case == "different":
        data["SurveyEntry"]["SurveyID"] = "SV_other"
    if case in ("value", "valid"):
        raw["Validation"]["Settings"]["ChoiceTotal"] = "10, 90" if case == "value" else "100"
    if case == "prompt":
        raw["QuestionText"] += "!!"
    if case in ("source", "missing"):
        elements[1]["Payload"]["QuestionText"] = "Revised" if case == "source" else "${e://Field/name}"
    if case == "duplicate":
        elements.insert(0, deepcopy(elements[0]))
    with pytest.raises(ValueError, match="scale_totals"):
        import_qsf(data, scale_totals=mapping)


@pytest.mark.parametrize("selector", ["HBAR", "HSLIDER"])
@pytest.mark.parametrize("total", [50, 100])
def test_confirm_one_listed_total(tmp_path, selector, total):
    data = ambiguous_scales(selector)
    raw = data["SurveyElements"][0]["Payload"]
    raw["Configuration"]["CustomStart"] = total == 100
    raw["Validation"]["Settings"]["ForceResponse"] = "ON"
    original = deepcopy(data)
    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(data))
    mapping = import_qsf(data).scale_totals
    mapping["QIDtrips"].update(independent=False, total=total)
    confirmed = tmp_path / "confirmed.json"
    confirmed.write_text(json.dumps(mapping))
    target = tmp_path / "confirmed.ep"
    result, receipt = invoke(path, target, "--scale-totals", str(confirmed))
    assert result.exit_code == 0, result.output
    assert receipt["data"]["scale_totals"] == mapping
    report = import_qsf(data, scale_totals=mapping)
    assert original == data
    assert any(d.feature == "ConfirmedScaleTotal" for d in report.diagnostics)
    assert not any(d.feature == "AmbiguousScaleTotal" for d in report.diagnostics)
    assert list(report.questions[0]["budget_sliders"]) == ["7", "2"]
    config = report.humanize_schema["questions"]["trips"]
    assert not config.get("optional")
    expected = [30, 41] if total == 100 else [0, 0]
    for saved in (Survey.git.load(target, sync_coop=False), Survey.from_qsf(data, scale_totals=mapping)):
        validate_humanize_schema(saved, report.humanize_schema)
        item = saved["trips"]
        assert item.question_type == "budget" and item.budget_sum == total
        assert "Estimate other twice other" in item.question_text
        assert [config["budget_slider_positions"][o] for o in item.question_options] == expected
        model = item.create_response_model()
        assert model(answer=[total - 1, 1]).answer == [total - 1, 1]
        with pytest.raises(QuestionAnswerValidationError):
            model(answer=[total, 1])


@pytest.mark.parametrize("decision", [
    {"independent": 0, "total": 100}, {"independent": True, "total": 100},
    {"independent": False}, {"total": 100}, {"independent": False, "total": 75},
    {"independent": False, "total": "100"}, {"independent": False, "total": 100.0},
    {"independent": False, "total": True}, {"independent": False, "total": 100, "row_ids": ["2", "7"]},
])
def test_exact_total_needs_one_explicit_decision(decision):
    data = ambiguous_scales()
    mapping = import_qsf(data).scale_totals
    mapping["QIDtrips"].update(decision)
    with pytest.raises(ValueError, match="scale_totals"):
        import_qsf(data, scale_totals=mapping)


@pytest.mark.parametrize("change", [
    {"CSSliderMin": 1}, {"CSSliderMax": 99}, {"CSSliderMax": 101},
    {"NumDecimals": "2"}, {"SnapToGrid": True}, {"ShowValue": False},
])
def test_exact_total_rejects_unsupported_controls(change):
    data = ambiguous_scales()
    data["SurveyElements"][0]["Payload"]["Configuration"].update(change)
    mapping = import_qsf(data).scale_totals
    mapping["QIDtrips"].update(independent=False, total=100)
    with pytest.raises(ValueError, match="scale_totals"):
        import_qsf(data, scale_totals=mapping)


def test_exact_total_rejects_contradictory_evidence(tmp_path):
    data = ambiguous_scales()
    mapping = import_qsf(data).scale_totals
    mapping["QIDtrips"].update(independent=False, total=100)
    with pytest.raises(ValueError, match="conflicts with complete rows"):
        import_qsf(data, scale_totals=mapping, scale_total_evidence=evidence(tmp_path / "data.csv"))


def fielded_table(path, change=None):
    import csv

    prompt = "Estimate [QIDother-QuestionText] twice [QIDother-QuestionText] - "
    rows = [
        ["trips_2", "trips_7", "Status", "Finished", "Progress", "ResponseId"],
        [prompt + "Train", prompt + "Bus", "Status", "Finished", "Progress", "ResponseId"],
        [json.dumps({"ImportId": v}) for v in ("QIDtrips_2", "QIDtrips_7", "status", "finished", "progress", "_recordId")],
        ["20", "10", "0", "1", "100", "private-a"],
        ["70", "60", "0", "1", "100", "private-b"],
        ["", "", "0", "1", "100", "private-c"],
    ]
    if change:
        i, j, value = change
        rows[i][j] = value
    with path.open("w", newline="") as stream:
        csv.writer(stream).writerows(rows)
    return path


@pytest.mark.parametrize("selector", ["HBAR", "HSLIDER"])
def test_draft_independent_scales_from_matched_totals(tmp_path, selector):
    data = ambiguous_scales(selector)
    path = tmp_path / "survey.qsf"
    path.write_text(json.dumps(data))
    table = fielded_table(tmp_path / "responses.csv")
    options = dict(scale_total_evidence=table, apply_scale_total_evidence=True)
    report = import_qsf(data, **options)
    assert report.scale_totals == import_qsf(data).scale_totals
    assert report.scale_totals["QIDtrips"]["independent"] is None
    expected = {"QIDtrips": dict(independent=True, below=1, within=0, above=1)}
    assert report.applied_scale_total_evidence == expected
    assert any(d.feature == "AppliedScaleTotalEvidence" for d in report.diagnostics)
    assert data == ambiguous_scales(selector)
    with pytest.raises(ValueError, match="review finding"):
        Survey.from_qsf(data, strict=True, **options)
    with pytest.warns(UserWarning):
        survey = Survey.from_qsf(data, **options)
    target = tmp_path / "draft.ep"
    result, receipt = invoke(path, target, "--scale-total-evidence", str(table), "--apply-scale-total-evidence")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["applied_scale_total_evidence"] == expected
    assert any(w["code"] == "QSF_APPLIED_SCALE_TOTAL_EVIDENCE" for w in receipt["warnings"])
    assert "private-" not in result.output + Path(str(target) + ".qsf-report.json").read_text()
    for saved in (survey, Survey.git.load(target, sync_coop=False)):
        validate_humanize_schema(saved, report.humanize_schema)
        assert saved.question_names[:2] == ["trips_7", "trips_2"]
        for name in saved.question_names[:2]:
            assert saved[name].create_response_model()(answer=85).answer == 85
            with pytest.raises(QuestionAnswerValidationError):
                saved[name].create_response_model()(answer=110)


@pytest.mark.parametrize("change", [
    (0, 2, "other"), (1, 0, "different prompt - Train"), (1, 1, "different row"),
    (2, 4, '{"ImportId":"status"}'), (3, 0, "40"), (4, 1, "30"),
    (3, 2, "1"), (3, 3, "0"), (3, 4, "99"), (3, 5, ""), (3, 5, "private-b"), (4, 0, ""),
])
def test_scale_draft_rejects_inconclusive_evidence(tmp_path, change):
    table = fielded_table(tmp_path / "local.csv", change)
    with pytest.raises(ValueError):
        import_qsf(ambiguous_scales(), scale_total_evidence=table, apply_scale_total_evidence=True)


def test_scale_draft_requires_only_evidence(tmp_path):
    data = ambiguous_scales()
    table = fielded_table(tmp_path / "local.csv")
    with pytest.raises(ValueError, match="apply_scale_total_evidence"):
        import_qsf(data, apply_scale_total_evidence=True)
    with pytest.raises(ValueError, match="apply_scale_total_evidence"):
        import_qsf(data, apply_scale_total_evidence=1, scale_total_evidence=table)
    with pytest.raises(ValueError, match="apply_scale_total_evidence"):
        import_qsf(data, apply_scale_total_evidence=True, scale_total_evidence=table,
                   scale_totals=import_qsf(data).scale_totals)
