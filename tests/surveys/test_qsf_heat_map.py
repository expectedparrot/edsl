from copy import deepcopy

import pytest

from edsl import QuestionImageClick, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_page_timers import source


def instrument():
    data, block, timer = source()
    raw = {
        "QuestionID": "QID4",
        "DataExportTag": "Location",
        "QuestionType": "HeatMap",
        "Selector": "Image",
        "QuestionText": "Select a place on the map.",
        "Width": 40,
        "Height": 50,
        "Clicks": 1,
        "GraphicID": "IM_map",
        "Choices": {"1": {"Display": "X,Y"}},
        "Validation": {"Settings": {"Type": "None", "ForceResponse": "OFF"}},
        "Regions": [
            {
                "Description": "City",
                "Type": "Polygon",
                "Shapes": [[{"X": 0, "Y": 0}, {"X": 20, "Y": 0}, {"X": 0, "Y": 20}]],
            }
        ],
    }
    block["BlockElements"].insert(-1, {"Type": "Question", "QuestionID": "QID4"})
    data["SurveyElements"].append(
        {"Element": "SQ", "PrimaryAttribute": "QID4", "Payload": raw}
    )
    return data, raw


@pytest.mark.parametrize("forced", ["ON", "OFF"])
def test_maps_image_slots_and_region_without_activating_disabled_validation(forced):
    data, raw = instrument()
    raw["Validation"]["Settings"].update(
        ForceResponse=forced, CustomValidation={"Logic": "disabled"}
    )
    files = {"IM_map": QuestionImageClick.example().stimulus_file()}
    report = import_qsf(data, graphics=files)
    (name,) = next(r["edsl_names"] for r in report.questions if r["qid"] == "QID4")
    reloaded = Survey.from_dict(report.survey.to_dict())[name]
    assert reloaded.question_type == "image_click"
    assert (
        reloaded.image_width,
        reloaded.image_height,
        reloaded.min_clicks,
        reloaded.max_clicks,
    ) == (40, 50, int(forced == "ON"), 1)
    assert reloaded.stimulus_file().base64_string == files["IM_map"].base64_string
    assert reloaded.region_hits([{"x": 5.25, "y": 4}]) == [True]
    assert reloaded.region_hits([{"x": 38, "y": 43}]) == [False]
    assert Survey.from_qsf(data, graphics=files)[name] == reloaded


@pytest.mark.parametrize(
    "cause", ["missing_asset", "script", "custom_validation", "slot_count", "shape"]
)
def test_unresolved_behavior_stays_under_review(cause):
    data, raw = instrument()
    files = {"IM_map": QuestionImageClick.example().stimulus_file()}
    if cause == "missing_asset":
        files.clear()
    elif cause == "script":
        raw["QuestionJS"] = "customSurveyScript()"
    elif cause == "custom_validation":
        raw["Validation"]["Settings"]["Type"] = "CustomValidation"
    elif cause == "slot_count":
        raw["Clicks"] = 2
    else:
        raw["Regions"][0]["Type"] = "Unrecognized"
    report = import_qsf(data, graphics=files)
    assert not next(r["edsl_names"] for r in report.questions if r["qid"] == "QID4")
    assert any(
        d.source_id == "QID4" and d.feature == "HeatMap" for d in report.diagnostics
    )


def test_archive_keeps_image_outside_live_survey():
    data, raw = instrument()
    block = data["SurveyElements"][2]["Payload"][0]
    archived = next(e for e in block["BlockElements"] if e.get("QuestionID") == "QID4")
    block["BlockElements"].remove(archived)
    data["SurveyElements"][2]["Payload"].append(
        {"ID": "BL_trash", "Type": "Trash", "BlockElements": [deepcopy(archived)]}
    )
    report = import_qsf(
        data,
        graphics={"IM_map": QuestionImageClick.example().stimulus_file()},
        include_archived_questions=True,
    )
    archive = report.archived_questions
    (name,) = next(r["edsl_names"] for r in archive.questions if r["qid"] == "QID4")
    assert name not in report.survey.question_names
    assert Survey.from_dict(archive.survey.to_dict())[name].region_hits([]) == [False]


def test_styled_map_prompt_uses_scoped_css_and_native_readable_text():
    from edsl.coop.coop_humanize_schema import validate_humanize_schema

    data, raw = instrument()
    block = data["SurveyElements"][2]["Payload"][0]["BlockElements"]
    block[:] = [e for e in block if e.get("QuestionID") != "QID3"]
    data["SurveyElements"] = [
        e for e in data["SurveyElements"] if e.get("PrimaryAttribute") != "QID3"
    ]
    raw["QuestionText"] = (
        '<p><span lang="sv" style="font-size:19px; mso-ansi-language:SV">'
        "<strong>Välkommen!</strong></span> välj en plats.</p>"
    )
    report = import_qsf(
        data, graphics={"IM_map": QuestionImageClick.example().stimulus_file()}
    )
    question = Survey.from_dict(report.survey.to_dict())["Location"]
    assert question.question_text == "Välkommen! välj en plats."
    schema = report.humanize_schema
    validate_humanize_schema(report.survey, schema)
    (paragraph,) = schema["questions"]["Location"]["prompt_content"]
    span, text = paragraph["children"]
    assert (span["lang"], span["style_id"], span["children"][0]["children"], text) == (
        "sv",
        1,
        ["Välkommen!"],
        " välj en plats.",
    )
    assert ".edsl-prompt-style-1 { font-size: 19px; }" in schema["survey"]["custom_css"]
    assert "mso-" not in schema["survey"]["custom_css"]


@pytest.mark.parametrize(
    "fragment",
    [
        '<span title="Unmapped tooltip">Pick</span>',
        '<iframe src="about:blank"></iframe>',
        '<span style="position:absolute">Pick</span>',
    ],
)
def test_unmapped_prompt_behavior_keeps_review_diagnostic(fragment):
    data, raw = instrument()
    raw["QuestionText"] = fragment
    report = import_qsf(
        data, graphics={"IM_map": QuestionImageClick.example().stimulus_file()}
    )
    assert any(
        d.feature == "HeatMap" and d.source_id == "QID4" for d in report.diagnostics
    )
    assert "Location" not in report.survey.question_names


def click_test(index, **attrs):
    locator = f"q://QID4/Region/{index}"
    return dict(
        LogicType="Question",
        Type="Expression",
        Operator="ClickedIn",
        QuestionID="QID4",
        ChoiceLocator=locator,
        LeftOperand=locator,
        QuestionIDFromLocator="QID4",
        **attrs,
    )


def validated_map(join):
    data, raw = instrument()
    raw["Regions"].append(
        {
            "Type": "Polygon",
            "Description": "Other",
            "Shapes": [[{"X": 25, "Y": 0}, {"X": 35, "Y": 0}, {"X": 25, "Y": 10}]],
        }
    )
    raw["Clicks"] = 2
    raw["Choices"]["2"] = {"Display": "X,Y"}
    clause = {"Type": "If", "0": click_test(0), "1": click_test(1, Conjuction=join)}
    raw["Validation"]["Settings"].update(
        Type="CustomValidation",
        CustomValidation={"Logic": {"Type": "BooleanExpression", "0": clause}},
    )
    return data, raw, clause


@pytest.mark.parametrize("join", ["And", "Or"])
def test_region_requirements_keep_their_boolean_meaning(join):
    from pydantic import ValidationError

    data, raw, _ = validated_map(join)
    raw["QuestionText"] = (
        '<font color="#000000"><span style="font-size: 16px;">&nbsp;</span></font>'
    )
    files = {"IM_map": QuestionImageClick.example().stimulus_file()}
    report = import_qsf(data, graphics=files)
    item = Survey.from_dict(report.survey.to_dict())["Location"]
    assert item.required_region_groups == ([[0], [1]] if join == "And" else [[0, 1]])
    left, right = {"x": 0, "y": 0}, {"x": 26.25, "y": 2}
    for points, allowed in [
        ([], False),
        ([{"x": 38, "y": 42}], False),
        ([left], join == "Or"),
        ([right], join == "Or"),
        ([left, left], join == "Or"),
        ([right, left], True),
        ([left, right, left], False),
    ]:
        if allowed:
            assert item.response_model(answer=points).model_dump()["answer"] == points
        else:
            with pytest.raises(ValidationError):
                item.response_model(answer=points)


@pytest.mark.parametrize(
    "case", ["unknown", "foreign", "missing", "conflicting", "mixed", "loop", "extra"]
)
def test_bad_region_logic_stays_under_review(case):
    data, raw, clause = validated_map("And")
    if case == "unknown":
        clause["0"] = click_test(2)
    elif case == "foreign":
        clause["0"]["QuestionIDFromLocator"] = "QID1"
    elif case == "missing":
        clause["1"].pop("Conjuction")
    elif case == "conflicting":
        clause["1"]["Conjunction"] = "Or"
    elif case == "mixed":
        clause["2"] = click_test(0, Conjunction="Or")
    elif case == "loop":
        clause["0"]["QuestionIsInLoop"] = "yes"
    else:
        raw["Validation"]["Settings"]["CustomValidation"]["Logic"]["1"] = deepcopy(
            clause
        )
    report = import_qsf(
        data, graphics={"IM_map": QuestionImageClick.example().stimulus_file()}
    )
    assert "Location" not in report.survey.question_names
    assert any(d.feature == "HeatMap" for d in report.diagnostics)


@pytest.mark.parametrize(
    "placement", ["branch", "display", "local", "same_page", "missing"]
)
def test_region_gates_only_use_a_submitted_answer(placement):
    from tests.surveys.test_qsf_native_randomization import instrument as build

    data = build([["4"], ["detail"], ["end"]])
    items = data["SurveyElements"]
    items[0]["Payload"] = instrument()[1]
    logic = {
        "Type": "BooleanExpression",
        "0": {
            "Type": "If",
            "0": click_test(8 if placement == "missing" else 0),
        },
    }
    flow = items[-1]["Payload"]["Flow"]
    if placement in ("branch", "missing"):
        flow[1] = {
            "Type": "Branch",
            "FlowID": "gate",
            "BranchLogic": logic,
            "Flow": [flow[1]],
        }
    else:
        items[1]["Payload"]["DisplayLogic"] = logic
        if placement in ("local", "same_page"):
            first, second, _ = items[-2]["Payload"]
            if placement == "local":
                first["BlockElements"].append({"Type": "Page Break"})
            first["BlockElements"].extend(second["BlockElements"])
            flow.pop(1)
    report = import_qsf(
        data, graphics={"IM_map": QuestionImageClick.example().stimulus_file()}
    )
    unresolved = [
        d.feature
        for d in report.diagnostics
        if d.feature in ("BranchLogic", "DisplayLogic")
    ]
    if placement in ("missing", "same_page"):
        assert unresolved
        return
    assert not unresolved
    stored = Survey.from_dict(report.survey.to_dict())
    for points, expected in [
        ([], "end"),
        ([{"x": 4, "y": 1}], "detail"),
        ([{"x": 26, "y": 1}], "end"),
    ]:
        assert (
            stored.next_question_with_instructions(
                "Location", {"Location": points}
            ).question_name
            == expected
        )


@pytest.mark.parametrize("force, minimum", [("ON", 2), ("OFF", 0)])
def test_multiple_click_slots_keep_required_count_and_ignore_inactive_regions(
    force, minimum
):
    from pydantic import ValidationError

    data, raw, _ = validated_map("And")
    raw["Validation"]["Settings"].update(Type="None", ForceResponse=force)
    report = import_qsf(
        data, graphics={"IM_map": QuestionImageClick.example().stimulus_file()}
    )
    question = Survey.from_dict(report.survey.to_dict())["Location"]
    assert question.required_region_groups == []
    assert question.min_clicks == minimum
    for n in range(4):
        points = [{"x": 30, "y": 40}] * n
        if minimum <= n <= 2:
            assert len(question.response_model(answer=points).answer) == n
        else:
            with pytest.raises(ValidationError):
                question.response_model(answer=points)


@pytest.mark.parametrize("policy", ["All", "None"])
def test_uniform_coordinate_slots_preserve_click_order(policy):
    data, raw = instrument()
    raw.update(Clicks=2, Randomization={"Type": policy, "Advanced": None, "TotalRandSubset": ""})
    raw["Choices"]["2"] = {"Display": "X,Y"}
    report = import_qsf(data, graphics={"IM_map": QuestionImageClick.example().stimulus_file()})
    assert not any(d.feature == "Randomization" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    name, = next(r["edsl_names"] for r in report.questions if r["qid"] == "QID4")
    assert name not in (survey.questions_to_randomize or [])
    assert survey[name].max_clicks == 2
    assert survey[name].region_hits([{"x": 35, "y": 41}, {"x": 1, "y": 2}]) == [True]


@pytest.mark.parametrize("case", ["subset", "order", "named"])
def test_unknown_coordinate_slot_order_stays_under_review(case):
    data, raw = instrument()
    raw["Randomization"] = {"Type": "All"}
    if case == "subset":
        raw["Randomization"]["TotalRandSubset"] = 1
    elif case == "order":
        raw["ChoiceOrder"] = ["1"]
    else:
        raw["Choices"]["1"]["Display"] = "First"
    report = import_qsf(data, graphics={"IM_map": QuestionImageClick.example().stimulus_file()})
    assert any(d.feature == "Randomization" for d in report.diagnostics)


@pytest.mark.parametrize("styled", [True, False])
def test_inline_map_wraps_the_click_surface_and_preserves_region_coordinates(styled):
    data, raw = instrument()
    raw["Configuration"] = {"TextPosition": "inline"}
    if styled:
        raw["QuestionText"] = '<p><span style="font-size:19px;">Pick a place.</span></p>'
    report = import_qsf(data, graphics={"IM_map": QuestionImageClick.example().stimulus_file()})
    row, = [r for r in report.questions if r["qid"] == "QID4"]
    assert row["image_text_position"] == "inline"
    name, = row["edsl_names"]
    css = report.humanize_schema["survey"]["custom_css"]
    root = f'.edsl-survey-item[data-question-name="{name}"] .edsl-image-click-question'
    assert root + " { display: flex; flex-wrap: wrap;" in css
    assert root + " > button { max-width: 100%; height: auto; flex: 0 0 auto; }" in css
    if styled:
        assert "font-size: 19px;" in css
    saved = Survey.from_dict(report.survey.to_dict())[name]
    assert (saved.image_width, saved.image_height) == (40, 50)
    assert saved.region_hits([{"x": 10, "y": 10}]) == [True]
    assert saved.region_hits([{"x": 11, "y": 10}]) == [False]


@pytest.mark.parametrize("config", [{"TextPosition": "unknown"}, {"TextPosition": "inline", "Offset": 5}])
def test_unrecognized_position_settings_stay_under_review(config):
    data, raw = instrument()
    raw["Configuration"] = config
    report = import_qsf(data, graphics={"IM_map": QuestionImageClick.example().stimulus_file()})
    assert any(d.feature == "HeatMap" for d in report.diagnostics)
    assert "Location" not in report.survey.question_names


def test_cli_lists_inline_maps_and_rehearsal_guide(tmp_path):
    import base64
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    data, raw = instrument()
    raw["Configuration"] = {"TextPosition": "inline"}
    path = tmp_path / "map.qsf"
    path.write_text(json.dumps(data))
    image = tmp_path / "stimulus.png"
    image.write_bytes(base64.b64decode(QuestionImageClick.example().stimulus_file().base64_string))
    runner = CliRunner()
    result = runner.invoke(app, [
        "surveys", "import-qsf", str(path), "--graphic", "IM_map", str(image),
        "--output", str(tmp_path / "map.ep"),
    ])
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)["data"]
    assert receipt["inline_maps"] == ["Location"]
    guide = runner.invoke(app, receipt["image_region_guide"].split()[1:])
    assert guide.exit_code == 0 and "flex-wrap" in guide.output
