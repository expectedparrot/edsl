from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument


def slider_source():
    data = instrument(groups=[("a", "b"), ("follow",)])
    questions = data["SurveyElements"]
    for i, e in enumerate(questions[:2], start=1):
        qid = f"QID{i}"
        e["PrimaryAttribute"] = qid
        e["Payload"].update(
            QuestionID=qid,
            QuestionType="Slider",
            Selector="HSLIDER",
            Choices={"1": {"Display": "rating"}},
            ChoiceOrder=["1"],
            Configuration={"CSSliderMin": 0, "CSSliderMax": 100, "NumDecimals": 1},
        )
        questions[-2]["Payload"][0]["BlockElements"][i - 1]["QuestionID"] = qid
    flow = questions[-1]["Payload"]["Flow"]
    write = {
        "Type": "EmbeddedData",
        "FlowID": "FL_fields",
        "Options": {"VarTypes": "Yes"},
        "EmbeddedData": [
            {"Field": key, "Type": "Custom", "Value": val, "VariableType": "Nominal"}
            for key, val in (
                ("score", "${q://QID1/TotalSum}"),
                ("difference", "$e{ q://QID1/TotalSum - q://QID2/TotalSum }"),
            )
        ],
    }
    test = {
        "Type": "Expression",
        "LogicType": "EmbeddedField",
        "LeftOperand": "difference",
        "Operator": "GreaterThanOrEqual",
        "RightOperand": "0",
    }
    branch = {
        "Type": "Branch",
        "FlowID": "FL_guard",
        "BranchLogic": {"Type": "BooleanExpression", "0": {"Type": "If", "0": test}},
        "Flow": [flow[-1]],
    }
    flow[1:] = [write, branch]
    return data, write


def test_saved_fields_and_branch_use_submitted_slider_values(tmp_path):
    data, _ = slider_source()
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    (assignment,) = report.assignments
    assert assignment["kind"] == "slider_field_write"
    path = str(tmp_path / "slider.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    score, difference = (
        survey[assignment["fields"][k]] for k in ("score", "difference")
    )
    (skip,) = survey.rule_collection.applicable_rules(
        survey.question_names.index("follow"), before_rule=True
    )
    for a, b, delta in [
        (49.9, 50, -0.1),
        (0, 0, 0),
        (50, 49.9, 0.1),
        (None, 2, -2),
        (None, None, 0),
    ]:
        ctx = {"a": {"answer": a}, "b": {"answer": b}}
        assert score.answer_question_directly(ctx)["answer"] == (
            a if a is not None else ""
        )
        value = difference.answer_question_directly(ctx)["answer"]
        assert value == delta
        assert bool(skip.evaluate({difference.question_name + ".answer": value})) == (
            delta < 0
        )


@pytest.mark.parametrize(
    "case",
    ["before_answers", "two_rows", "unsupported_math", "unknown_options", "reassigned"],
)
def test_unresolved_slider_fields_cannot_route_a_branch(case):
    data, write = slider_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if case == "before_answers":
        flow[0], flow[1] = flow[1], flow[0]
    elif case == "two_rows":
        q = data["SurveyElements"][0]["Payload"]
        q["Choices"]["2"] = {"Display": "other"}
        q["ChoiceOrder"].append("2")
    elif case == "unknown_options":
        write["Options"]["unknown"] = True
    elif case == "reassigned":
        flow.append(deepcopy(write))
        flow[-1]["FlowID"] = "FL_again"
    else:
        write["EmbeddedData"][1]["Value"] = "$e{ q://QID1/TotalSum / 2 }"
    report = import_qsf(data)
    assert not any(a["kind"] == "slider_field_write" for a in report.assignments)
    assert any(
        d.source_id == "FL_guard" and d.feature == "BranchLogic"
        for d in report.diagnostics
    )


def test_slider_pipes_use_source_row_ids_and_submitted_values(tmp_path):
    from tests.surveys.test_qsf_text_piping import source

    data, _, follow = source()
    earlier = data["SurveyElements"][1]["Payload"]
    earlier.update(
        QuestionType="Slider", Selector="HSLIDER",
        ChoiceOrder=["7", "2"], Choices={"7": {"Display": "A"}, "2": {"Display": "B"}},
        Labels={"2": {"Display": "High"}, "1": {"Display": "Very<br>low"}},
        Validation={"Settings": {"ForceResponse": "ON", "Type": "None"}},
        Configuration={"CSSliderMin": 0, "CSSliderMax": 10, "NumDecimals": 1,
                       "CustomStart": True, "SliderStartPositions": {"7": 0.5, "2": 0},
                       "ShowValue": False, "GridLines": 10, "CenterLabels": True},
    )
    follow["QuestionText"] = "Total ${q://QID1/TotalSum}. Row B ${q://QID1/ChoiceNumericEntryValue/2}."
    report = import_qsf(data)
    report.survey.git.save(tmp_path / "range.ep")
    survey = Survey.git.load(tmp_path / "range.ep", sync_coop=False)
    a, b, target = survey.question_names
    for name, start in [(a, 5), (b, 0)]:
        fmt = report.humanize_schema["questions"][name]["format"]
        assert fmt == {"type": "slider", "min": 0, "max": 10, "step": 0.1,
                       "labels": ["Very\nlow", "High"], "center_labels": True, "show_value": False,
                       "grid_intervals": 10, "initial_position": start}
        assert survey[name].max_decimal_places == 1
    assert survey[target].render({a: {"answer": 0.1}, b: {"answer": 0.2}}).question_text == "Total 0.3. Row B 0.2."
    assert survey[target].render({b: {"answer": 0}}).question_text == "Total . Row B 0."
    earlier["Validation"]["Settings"]["ForceResponse"] = "OFF"
    assert "${q://QID1/TotalSum}" in import_qsf(data).survey[target].question_text
    earlier["Configuration"]["NotApplicable"] = True
    with_na = import_qsf(data)
    assert with_na.survey[a].not_applicable_label == "Not Applicable"
    assert "${q://QID1/TotalSum}" in with_na.survey[target].question_text
    assert "${q://QID1/ChoiceNumericEntryValue/2}" in with_na.survey[target].question_text


def test_rich_slider_captions_keep_per_caption_styles_across_rows(tmp_path):
    from edsl.coop.coop_humanize_schema import validate_humanize_schema
    from tests.surveys.test_qsf_text_piping import source

    data, _, _ = source()
    raw = data["SurveyElements"][1]["Payload"]
    raw.update(
        QuestionType="Slider", Selector="HSLIDER",
        Choices={"1": {"Display": "A"}, "2": {"Display": "B"}}, ChoiceOrder=["1", "2"],
        Labels={
            "4": {"Display": '<b style="color: rgb(0, 0, 255)">High</b>'},
            "2": {"Display": '<div style="text-align: left">Very<br><em>low</em></div>'},
        },
        Configuration={"CSSliderMin": 0, "CSSliderMax": 10, "NumDecimals": 0},
    )
    result = import_qsf(data)
    path = tmp_path / "labels.ep"
    result.survey.git.save(path)
    schema = result.humanize_schema
    validate_humanize_schema(Survey.git.load(path, sync_coop=False), schema)
    for name in result.survey.question_names[:2]:
        labels = schema["questions"][name]["format"]["labels"]
        low, high = (label[0] for label in labels)
        assert low["children"] == ["Very", {"tag": "br"}, {"tag": "em", "children": ["low"]}]
        assert high["tag"] == "b" and high["children"] == ["High"]
        root = f'.edsl-survey-item[data-question-name="{name}"] .edsl-slider-caption-'
        assert root + "1 .edsl-prompt-style-1 { text-align: left; }" in schema["survey"]["custom_css"]
        assert root + "2 .edsl-prompt-style-1 { color: #0000ff; }" in schema["survey"]["custom_css"]

    raw["Labels"]["4"]["Display"] = '<img src="missing.png">'
    result = import_qsf(data)
    assert not result.slider_settings
    assert not result.message_css


def test_slider_defaults_are_attached_to_source_row_ids(tmp_path):
    from edsl.coop.coop_humanize_schema import validate_humanize_schema

    data, _ = slider_source()
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(Choices={str(i): {"Display": f"Row {i}"} for i in (7, 2, 9)}, ChoiceOrder=[9, 7, 2])
    raw["Configuration"].update(CSSliderMin=-5, CSSliderMax=5, CustomStart=True,
                                SliderStartPositions={"9": 0, "7": 0.504, "2": 0.25})
    raw["DefaultChoices"] = {"7": {"Value": "0"}, "2": {"Value": -2.5}, "1": []}
    report = import_qsf(data)
    names = next(r["edsl_names"] for r in report.questions if r["qid"] == "QID1")
    schema = report.humanize_schema
    path = tmp_path / "defaults.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, schema)
    assert not any(d.source_id == "QID1" and d.feature == "DefaultChoices" for d in report.diagnostics)
    assert [schema["questions"][n]["format"].get("default_value") for n in names] == [None, 0, -2.5]
    assert "initially selected" not in str(survey[names[0]].question_presentation)
    assert "initially selected value is -2.5" in str(survey[names[2]].question_presentation)


@pytest.mark.parametrize("entry", [{"Value": 101}, {"Value": 0.01}, {"Value": "${e://Field/rating}"},
                                    {"Value": "NaN"}, {"Value": 1, "Unknown": True}])
def test_invalid_or_dynamic_slider_default_stays_under_review(entry):
    data, _ = slider_source()
    raw = data["SurveyElements"][0]["Payload"]
    raw["DefaultChoices"] = {"1": entry}
    report = import_qsf(data)
    assert "a" not in report.slider_settings
    assert any(d.source_id == "QID1" and d.feature == "DefaultChoices" for d in report.diagnostics)


@pytest.mark.parametrize("value", [75, "0", 0, "-12.5"])
def test_slider_default_takes_precedence_over_an_unanswered_position(value):
    data, _ = slider_source()
    raw = data["SurveyElements"][0]["Payload"]
    raw["DefaultChoices"] = {"1": {"Value": value}}
    raw["Configuration"].update(CSSliderMin=-100, CustomStart=True, SliderStartPositions={"1": 0})
    report = import_qsf(data)
    fmt = report.humanize_schema["questions"]["a"]["format"]
    assert fmt["initial_position"] == -100
    assert fmt["default_value"] == float(value)
    assert not any(d.feature == "DefaultChoices" for d in report.diagnostics)
    raw["Selector"] = "HBAR"
    assert "a" not in import_qsf(data).slider_settings


@pytest.mark.parametrize("advanced", [None, ""])
def test_inactive_order_settings_preserve_authored_slider_row_order(advanced):
    data, _ = slider_source()
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(Choices={"7": {"Display": "Left"}, "2": {"Display": "Right"}}, ChoiceOrder=[2, 7])
    policy = {"Type": "None", "Advanced": advanced, "TotalRandSubset": "",
              "EvenPresentation": False, "ConsistentScaleReversal": "false"}
    raw.update(Randomization=policy, AnswerRandomization=policy.copy())
    original = deepcopy(data)
    report = import_qsf(data)
    names = next(r["edsl_names"] for r in report.questions if r["qid"] == "QID1")
    assert len(names) == 2
    assert "Right" in report.survey[names[0]].question_text
    assert "Left" in report.survey[names[1]].question_text
    assert all(n in report.slider_settings for n in names)
    assert not any(p["kind"] == "slider_row_order" for p in report.assignments)
    assert not any(d.source_id == "QID1" and d.feature == "Randomization" for d in report.diagnostics)
    assert data == original


def test_explicit_empty_slider_layout_has_no_reversal_pool():
    data, _ = slider_source()
    raw = data["SurveyElements"][0]["Payload"]
    expected = import_qsf(data)
    raw["Randomization"] = {"Type": "None", "Advanced": None, "TotalRandSubset": "",
                            "ConsistentScaleReversal": True}
    report = import_qsf(data)
    assert report.slider_settings == expected.slider_settings
    assert report.survey.to_dict() == expected.survey.to_dict()
    assert not any(d.feature == "Randomization" for d in report.diagnostics)


@pytest.mark.parametrize("setting", [
    {"EvenPresentation": True}, {"ConsistentScaleReversal": True},
    {"Advanced": {"RandomSubSet": ["7"]}}, {"TotalRandSubset": "1"}, {"UnknownSetting": True},
])
def test_contradictory_disabled_order_keeps_its_review_finding(setting):
    data, _ = slider_source()
    raw = data["SurveyElements"][0]["Payload"]
    raw["Randomization"] = {"Type": "None", **setting}
    report = import_qsf(data)
    assert not report.slider_settings.get("a")
    assert any(d.source_id == "QID1" and d.feature == "Randomization" for d in report.diagnostics)


@pytest.mark.parametrize("selector", ["HSLIDER", "HBAR"])
def test_absent_slider_position_map_starts_unanswered_at_the_scale_minimum(selector):
    data, _ = slider_source()
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(Selector=selector, Choices={"4": {"Display": "A"}, "2": {"Display": "B"}}, ChoiceOrder=[4, 2])
    raw["Configuration"].update(CustomStart=True, CSSliderMin=1, CSSliderMax=5)
    report = import_qsf(data)
    names = report.questions[0]["edsl_names"]
    assert len(names) == 2
    for name in names:
        fmt = report.humanize_schema["questions"][name]["format"]
        assert fmt["min"] == 1
        assert "initial_position" not in fmt and "default_value" not in fmt
        assert "keyboard_start" not in fmt
    raw["Configuration"]["SliderStartPositions"] = {"4": 0.5}
    partial = import_qsf(data)
    formats = [partial.humanize_schema["questions"][n]["format"] for n in names]
    assert formats[0]["initial_position"] == 3 and "keyboard_start" not in formats[0]
    assert formats[1]["keyboard_start"] == "midpoint"
    assert "initial_position" not in formats[1] and "default_value" not in formats[1]


@pytest.mark.parametrize("positions,limit,defaults", [
    ({"4": 0}, 4, {}),  # 1..4 in whole units has no selectable midpoint
    ({"4": 0}, 5, {"2": {"Value": 3}}),
    ({"4": 0, "2": None}, 5, {}),
    ({"4": 0, "2": "bad"}, 5, {}),
    ([0, 0], 5, {}),
])
def test_partial_slider_map_requires_valid_unanswered_rows(positions, limit, defaults):
    data, _ = slider_source()
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(Choices={"4": {"Display": "A"}, "2": {"Display": "B"}}, ChoiceOrder=[4, 2],
               DefaultChoices=defaults)
    raw["Configuration"].update(CustomStart=True, CSSliderMin=1, CSSliderMax=limit, NumDecimals=0,
                                SliderStartPositions=positions)
    report = import_qsf(data)
    assert not set(report.questions[0]["edsl_names"]).intersection(report.slider_settings)


@pytest.mark.parametrize("grid,expected_step", [(4, 0.25), (3, None)])
def test_snapped_slider_preserves_selectable_values(grid, expected_step):
    data, _ = slider_source()
    raw = data["SurveyElements"][0]["Payload"]
    raw["Configuration"].update(CSSliderMin=-0.1, CSSliderMax=0.9, NumDecimals=2,
                                GridLines=grid, SnapToGrid=True)
    result = import_qsf(data)
    row = next(row for row in result.questions if row["qid"] == raw["QuestionID"])
    name, = row["edsl_names"]
    if expected_step is None:
        assert result.slider_settings[name]["format"]["tick_values"] == [-0.1, 0.23, 0.57, 0.9]
        assert result.survey[name].allowed_values == [-0.1, 0.23, 0.57, 0.9]
    else:
        assert result.survey[name].step == expected_step
        assert result.slider_settings[name]["format"]["step"] == expected_step
        assert result.survey[name].create_response_model()(answer="0.15").answer == 0.15


@pytest.mark.parametrize(
    ("start", "supported"),
    [(0.5006226650062267, True), (0.499, True), (0.505, False), (0.54, False)],
)
def test_custom_start_that_rounds_to_a_snapped_tick(start, supported):
    data, _ = slider_source()
    raw = data["SurveyElements"][0]["Payload"]
    raw["Configuration"].update(CSSliderMin=0, CSSliderMax=100, NumDecimals=0,
                                GridLines=10, SnapToGrid=True, CustomStart=True,
                                SliderStartPositions={"1": start})
    result = import_qsf(data)
    row = next(row for row in result.questions if row["qid"] == raw["QuestionID"])
    name, = row["edsl_names"]
    if supported:
        fmt = result.slider_settings[name]["format"]
        assert fmt["initial_position"] == pytest.approx(100 * start)
        assert fmt["step"] == result.survey[name].step == 10
        assert "default_value" not in fmt
    else:
        assert name not in result.slider_settings


@pytest.mark.parametrize("selector", ["HSLIDER", "HBAR"])
@pytest.mark.parametrize("enabled", [True, False])
def test_slider_alternate_response_is_separate_from_axis_and_optional_blank(selector, enabled):
    data = instrument([["rating"]])
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(
        QuestionType="Slider", Selector=selector, Choices={"1": {"Display": "Rating"}},
        ChoiceOrder=[1], Validation={"Settings": {"ForceResponse": "ON", "Type": "None"}},
        Labels={"NA": {"Display": "No opinion"}, "3": {"Display": "High"}, "1": {"Display": "Low"}},
        Configuration={
            "CSSliderMin": 0, "CSSliderMax": 10, "NumDecimals": 0,
            "NotApplicable": enabled, "NotApplicableText": "No opinion",
            "GridLines": 5, "SnapToGrid": True, "CenterLabels": True,
        },
    )
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    settings = report.slider_settings["rating"]
    assert not settings["optional"]
    assert settings["format"]["labels"] == ["Low", "High"]
    saved = Survey.from_dict(report.survey.to_dict())["rating"]
    assert saved.not_applicable_label == ("No opinion" if enabled else None)
    assert saved.step == 2
    assert saved._validate_answer({"answer": "0"})["answer"] == 0
    if enabled:
        assert saved._validate_answer({"answer": "NA"})["answer"] == "NA"


@pytest.mark.parametrize("label", ["", "${e://Field/label}", "<strong>Prefer not</strong>", "conflict"])
def test_unresolved_alternate_labels_keep_slider_for_review(label):
    data, _ = slider_source()
    raw = data["SurveyElements"][0]["Payload"]
    raw["Configuration"].update(NotApplicable=True)
    raw["Labels"] = {"NA": {"Display": label}}
    if label == "conflict":
        raw["Configuration"]["NotApplicableText"] = "Different label"
    report = import_qsf(data)
    assert "a" not in report.slider_settings
    assert report.survey["a"].not_applicable_label is None


def test_explicit_na_exports_as_blank_only_on_slider_rows(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    data = instrument([["left", "right", "comment"]])
    for entry in data["SurveyElements"][:2]:
        entry["Payload"].update(
            QuestionType="Slider", Selector="HSLIDER",
            Choices={"1": {"Display": "Rating"}}, ChoiceOrder=[1],
            Configuration={"CSSliderMin": 0, "CSSliderMax": 10, "NumDecimals": 0,
                           "NotApplicable": True, "NotApplicableText": "Never used"},
        )
    report = import_qsf(data)
    answers = {"left": "NA", "right": 0, "comment": "NA"}
    assert report.encode_slider_answers(answers) == {"left": "", "right": 0}
    assert answers["left"] == "NA"
    assert report.encode_slider_answers({"right": 1}) == {"right": 1}
    src = tmp_path / "ratings.qsf"
    src.write_text(json.dumps(data))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(src), "--output", str(tmp_path / "ratings.ep"),
    ])
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)["data"]
    assert receipt["slider_alternatives"] == report.slider_alternatives
    assert receipt["slider_alternatives"]["left"] == {
        "label": "Never used", "answer": "NA", "export": "",
    }


def test_legacy_captions_translate_presentation_hints_and_keep_each_scope(tmp_path):
    from edsl.coop.coop_humanize_schema import validate_humanize_schema

    data, _ = slider_source()
    raw = data["SurveyElements"][0]["Payload"]
    raw["Labels"] = {
        "8": {"Display": '<strong>Somewhat</font></strong>'},
        "3": {"Display": '<div align="center"><font style="color: red" size="3" color="#000000">Low</font>'},
        "9": {"Display": '<div align="RIGHT"><b id="docs-internal-guid-12345678-1234-1234-1234-123456789abc">High</b></div></div>'},
    }
    result = import_qsf(data)
    path = tmp_path / "legacy.ep"
    result.survey.git.save(path, sync_coop=False)
    schema = result.humanize_schema
    validate_humanize_schema(Survey.git.load(path, sync_coop=False), schema)
    low, middle, high = schema["questions"]["a"]["format"]["labels"]
    assert low[0]["children"] == [{"tag": "span", "style_id": 2, "children": ["Low"]}]
    assert middle == [{"tag": "strong", "children": ["Somewhat"]}]
    assert high[0]["children"] == [{"tag": "b", "children": ["High"]}]
    css = schema["survey"]["custom_css"]
    assert "caption-1 .edsl-prompt-style-1 { text-align: center; }" in css
    assert "caption-1 .edsl-prompt-style-2 { font-size: medium; color: #000000; color: red; }" in css
    assert "caption-3 .edsl-prompt-style-1 { text-align: right; }" in css


@pytest.mark.parametrize("caption", [
    '<div align="center; color:red">x</div>', '<font color="#ff00aa; color:red">x</font>',
    '<font size="0">x</font>', '<font onclick="go()">x</font>', '<b id="anchor">x</b>',
    '<font size="3"><b>x</font></b>', '<div><span>x</div>', '<font size="3">${e://Field/code}</font>',
])
def test_legacy_slider_fragments_reject_unhandled_markup(caption):
    data, _ = slider_source()
    data["SurveyElements"][0]["Payload"]["Labels"] = {
        "1": {"Display": '<div align="center">Low</div>'}, "2": {"Display": caption},
    }
    result = import_qsf(data)
    assert "a" not in result.slider_settings
    assert "a" not in result.message_css


@pytest.mark.parametrize(("low", "high", "count", "ticks"), [
    (1, 7, 7, [1, 2, 3, 4, 4, 5, 6, 7]),
    (0, 11, 10, [0, 1, 2, 3, 4, 6, 7, 8, 9, 10, 11]),
    (-3, 0, 2, [-3, -2, 0]),
])
def test_irregular_slider_ticks_preserve_both_positions_and_answers(tmp_path, low, high, count, ticks):
    from edsl.coop.coop_humanize_schema import validate_humanize_schema
    from edsl.coop.exceptions import HumanizeSchemaValidationError
    from pydantic import ValidationError

    data, _ = slider_source()
    raw = data["SurveyElements"][0]["Payload"]
    raw["Configuration"].update(CSSliderMin=low, CSSliderMax=high, NumDecimals=0,
                                GridLines=count, SnapToGrid=True)
    report = import_qsf(data)
    path = tmp_path / "rounded.ep"
    report.survey.git.save(path)
    saved = Survey.git.load(path, sync_coop=False)
    name, = report.questions[0]["edsl_names"]
    fmt = report.humanize_schema["questions"][name]["format"]
    assert fmt["tick_values"] == ticks
    assert saved[name].allowed_values == sorted(set(ticks))
    validate_humanize_schema(saved, report.humanize_schema)
    model = saved[name].create_response_model()
    for value in range(low, high + 1):
        if value in ticks:
            assert model(answer=value).answer == value
        else:
            with pytest.raises(ValidationError):
                model(answer=value)
    changed = deepcopy(report.humanize_schema)
    changed["questions"][name]["format"]["tick_values"][1] = low
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(saved, changed)


@pytest.mark.parametrize("change", [
    {"GridLines": 1000000000}, {"CustomStart": True, "SliderStartPositions": {"1": 0.31}},
])
def test_irregular_grid_keeps_ambiguous_starts_and_excessive_counts_under_review(change):
    data, _ = slider_source()
    raw = data["SurveyElements"][0]["Payload"]
    raw["Configuration"].update(CSSliderMin=0, CSSliderMax=11, GridLines=10,
                                NumDecimals=0, SnapToGrid=True)
    raw["Configuration"].update(change)
    report = import_qsf(data)
    assert report.questions[0]["edsl_names"][0] not in report.slider_settings


def test_rounded_slider_cli_links_to_reproducible_guide(tmp_path):
    import json
    import shlex
    from click.testing import CliRunner
    from edsl.__main__ import app
    from tests.test_cli_qsf import invoke

    data, _ = slider_source()
    raw = data["SurveyElements"][0]["Payload"]
    raw["Configuration"].update(CSSliderMin=1, CSSliderMax=7, NumDecimals=0,
                                GridLines=7, SnapToGrid=True)
    path = tmp_path / "slider.qsf"
    path.write_text(json.dumps(data))
    result, response = invoke(path, tmp_path / "slider.ep")
    assert result.exit_code == 0, result.output
    assert list(response["data"]["slider_ticks"].values()) == [[1, 2, 3, 4, 4, 5, 6, 7]]
    guide = CliRunner().invoke(app, shlex.split(response["data"]["slider_tick_guide"])[1:])
    assert guide.exit_code == 0, guide.output
    text = json.loads(guide.output)["data"]["files"][0]["content"]
    exec(text.split("```python")[1].split("```")[0], {})
