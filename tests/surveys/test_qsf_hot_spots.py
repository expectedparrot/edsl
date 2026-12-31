import json

import pytest
from PIL import Image

from edsl import FileStore, Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.coop.exceptions import HumanizeSchemaValidationError
from edsl.interop.qsf import import_qsf
from test_qsf_import import instrument


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "map.png"
    Image.new("RGB", (200, 100), "white").save(path)
    data = instrument()
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(
        QuestionType="HotSpot", Selector="OnOff", Visibility="HiddenUntilHover",
        GraphicID="IM_map", GraphicVersion=2, Width=200, Height=100,
        QuestionText='Find <span style="font-size: 16px">one</span> area.',
        Answers={"1": {"Display": "Off"}, "2": {"Display": "On"}},
        Choices={"3": {"Display": "West"}, "7": {"Display": "East"}},
        ChoiceOrder=[7, 3],
        Regions=[
            dict(ChoiceID=cid, Description=label, Type="Polygon", Shapes=[[
                {"X": x, "Y": 0}, {"X": x + 100, "Y": 0}, {"X": x + 50, "Y": 100},
            ]])
            for cid, label, x in [("3", "West", 0), ("7", "East", 100)]
        ],
        Validation={"Settings": {"Type": "ChoiceRange", "MinChoices": "1", "MaxChoices": "1"}},
    )
    return data, raw, {("IM_map", "2"): FileStore(str(path))}


def test_region_click_is_an_ordinary_checkbox_answer(source):
    data, raw, files = source
    raw["Regions"][1]["Shapes"][0][0]["Y"] = -5e-15
    archive = dict(raw, QuestionID="QID3", DataExportTag="copy_map", Visibility="AlwaysVisible",
                   Validation={"Settings": {"Type": "None"}})
    data["SurveyElements"].append(dict(Element="SQ", PrimaryAttribute="QID3", Payload=archive))
    report = import_qsf(data, graphics=files, include_archived_questions=True)
    for pkg, key, visible in [(report, "feedback", False), (report.archived_questions, "copy_map", True)]:
        survey = Survey.from_dict(pkg.survey.to_dict())
        q = survey[key]
        assert q.question_type == "checkbox" and q.question_options == ["East", "West"]
        assert q.question_text == "Find one area.\n\n![]({{ scenario.qsf_graphic_IM_map_2 }})"
        assert (q.min_selections, q.max_selections) == ((0, 2) if visible else (1, 1))
        assert pkg.scenario_list[0]["qsf_graphic_IM_map_2"] == files["IM_map", "2"]
        assert pkg.checkboxes[key].choices == {"7": "East", "3": "West"}
        assert pkg.checkboxes[key].encode(["West"])["selected"] == ["3"]
        schema = json.loads(json.dumps(pkg.humanize_schema))
        validate_humanize_schema(survey, schema)
        entry = schema["questions"][key]
        assert entry["optional"] is visible and entry["select_all"] is None
        spec = entry["hot_spot"]
        assert spec["show_outlines"] is visible
        assert spec["prompt_content"][1]["children"] == ["one"]
        assert spec["regions"]["East"] == [[100, 0], [200, 0], [150, 100]]
        del spec["regions"]["East"]
        with pytest.raises(HumanizeSchemaValidationError, match="checkbox options"):
            validate_humanize_schema(survey, schema)


@pytest.mark.parametrize("reason", ["image", "like", "custom", "default", "duplicate", "coordinate", "area"])
def test_reject_unmapped_hot_spot(source, reason):
    data, raw, files = source
    if reason == "image":
        files.clear()
    elif reason == "like":
        raw["Selector"] = "LikeDislike"
    elif reason == "custom":
        raw["Validation"]["Settings"]["Type"] = "CustomValidation"
    elif reason == "default":
        raw["DefaultChoices"] = {"3": {"Value": "3"}}
    elif reason == "duplicate":
        raw["Regions"][1] = raw["Regions"][0]
    elif reason == "coordinate":
        raw["Regions"][0]["Shapes"][0][0]["X"] = 201
    else:
        raw["Regions"][0]["Shapes"][0][2]["Y"] = 0
    report = import_qsf(data, graphics=files)
    assert not report.questions[-1]["edsl_names"]
    assert report.scenario_list is None


@pytest.mark.parametrize("defaults,expected", [
    ({"3": {"Value": "2"}, "7": {"Value": 1}}, ["West"]),
    ({"3": {"Value": 2}, "7": {"Value": "2"}}, ["East", "West"]),
    ({"7": {"Value": 2}}, ["East"]),
    ({"7": {"Value": 1}}, []),
])
def test_initial_regions_follow_ids_and_survive_archiving(source, defaults, expected):
    data, raw, files = source
    raw["DefaultChoices"] = defaults
    raw["Validation"] = {"Settings": {"Type": "None"}}
    archive = dict(raw, QuestionID="QID3", DataExportTag="copy_map")
    data["SurveyElements"].append(dict(Element="SQ", PrimaryAttribute="QID3", Payload=archive))
    report = import_qsf(data, graphics=files, include_archived_questions=True)
    for pkg, name in [(report, "feedback"), (report.archived_questions, "copy_map")]:
        schema = json.loads(json.dumps(pkg.humanize_schema))
        survey = Survey.from_dict(pkg.survey.to_dict())
        validate_humanize_schema(survey, schema)
        assert schema["questions"][name].get("preselected_options", []) == expected
        if expected:
            assert ", ".join(expected) in str(survey[name].question_presentation)
        assert pkg.checkboxes[name].encode(["West"])["selected"] == ["3"]


@pytest.mark.parametrize("defaults", [
    {"3": {"Value": 2}, "7": {"Value": 2}},
    {"9": {"Value": 1}},
    {"3": {"Value": 2, "Other": True}},
    {"3": {"Value": True}},
    {"3": 2},
])
def test_invalid_or_over_limit_defaults_require_review(source, defaults):
    data, raw, files = source
    raw["DefaultChoices"] = defaults
    report = import_qsf(data, graphics=files)
    assert not report.hot_spot_settings and report.scenario_list is None


@pytest.mark.parametrize("bad", ["other", "duplicate", "maximum", "exclusive"])
def test_checkbox_schema_checks_labels_and_limits(source, bad):
    data, raw, files = source
    if bad == "exclusive":
        raw["Validation"] = {"Settings": {"Type": "None"}}
    report = import_qsf(data, graphics=files)
    schema = report.humanize_schema
    entry = schema["questions"]["feedback"]
    entry["preselected_options"] = {
        "other": ["Nowhere"], "duplicate": ["East", "East"],
    }.get(bad, ["West", "East"])
    if bad == "exclusive":
        entry["exclusive_options"] = ["West"]
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(report.survey, schema)


@pytest.mark.parametrize("variant", ["required", "other_question", "off", "extra", "crossed", "message"])
def test_hot_spot_count_in_custom_editor(source, variant):
    data, raw, files = source
    qid = raw["QuestionID"] if variant != "other_question" else "QID1"
    locator = f"q://{qid}/SelectedAnswerCount/{1 if variant == 'off' else 2}"
    test = dict(QuestionID=qid, QuestionIsInLoop="no", QuestionIDFromLocator=qid,
                ChoiceLocator=locator, LeftOperand=locator, Operator="GreaterThanOrEqual",
                RightOperand="1", LogicType="Question", Type="Expression")
    group = {"Type": "If", "0": test}
    custom = {"Logic": {"Type": "BooleanExpression", "0": group},
              "Message": {"subMessageID": "VE_FORCE_RESPONSE"}}
    raw["Validation"]["Settings"].update(Type="CustomValidation", CustomValidation=custom)
    raw["QuestionText"] = "<p>Select</span></p><ul><li>One or more</li></ul>"
    if variant == "extra":
        group["1"] = dict(test, Conjunction="Or")
    if variant == "crossed":
        raw["QuestionText"] = "<span><strong>Choose</span></strong>"
    if variant == "message":
        custom["Message"]["subMessageID"] = "CUSTOM"
    report = import_qsf(data, graphics=files)
    if variant == "required":
        item = report.survey["feedback"]
        assert (item.min_selections, item.max_selections) == (1, 2)
        settings = report.hot_spot_settings["feedback"]
        assert not settings["optional"]
        assert settings["hot_spot"]["prompt_content"][1]["tag"] == "ul"
    else:
        assert not report.hot_spot_settings


@pytest.mark.parametrize("minimum", ["1", ""])
def test_rating_regions_keep_source_ids_and_count_both_polarities(source, minimum):
    from pydantic import ValidationError

    data, raw, files = source
    raw.update(
        Selector="LikeDislike",
        QuestionText='<span style="mso-bidi-language: AR-SA; mso-fareast-theme-font: minor-latin; font-size: 10pt">Map</span>',
        Answers={"1": {"Display": "Dislike"}, "2": {"Display": "Neutral"}, "3": {"Display": "Like"}},
    )
    raw["Validation"]["Settings"]["MinChoices"] = minimum
    archive = dict(raw, QuestionID="QID3", DataExportTag="copy_map")
    data["SurveyElements"].append(dict(Element="SQ", PrimaryAttribute="QID3", Payload=archive))
    report = import_qsf(data, graphics=files, include_archived_questions=True)
    for pkg, key in [(report, "feedback"), (report.archived_questions, "copy_map")]:
        survey = Survey.from_dict(pkg.survey.to_dict())
        q = survey[key]
        assert q.question_type == "matrix" and q.question_items == ["East", "West"]
        assert q.question_options == ["Dislike", "Neutral", "Like"]
        assert (q.neutral_option, q.min_non_neutral, q.max_non_neutral) == ("Neutral", int(minimum or 0), 1)
        mapping = next(row["region_ratings"] for row in pkg.questions if key in row["edsl_names"])
        assert mapping["regions"] == {"7": "East", "3": "West"}
        assert mapping["ratings"]["3"] == "Like"
        schema = json.loads(json.dumps(pkg.humanize_schema))
        validate_humanize_schema(survey, schema)
        cfg = schema["questions"][key]
        assert cfg["optional"] == (minimum == "")
        assert cfg["hot_spot"]["regions"]["East"][0] == [100, 0]
        model = q.create_response_model()
        model(**q._simulate_answer())
        assert "Row 0: [[100, 0]" in str(q.question_presentation)
        assert model(answer={"0": 2, "1": 1}).model_dump()["answer"] == {"East": "Like", "West": "Neutral"}
        for choice in ("Like", "Dislike"):
            model(answer={"East": choice, "West": "Neutral"})
        blank = {"East": "Neutral", "West": "Neutral"}
        if not minimum:
            model(answer=blank)
        for invalid in [{"East": "Like", "West": "Dislike"}, {"East": "Like"},
                        {"East": "Like", "West": "Neutral", "X": "Neutral"}] + ([blank] if minimum else []):
            with pytest.raises(ValidationError):
                model(answer=invalid)
        del cfg["hot_spot"]["regions"]["East"]
        with pytest.raises(HumanizeSchemaValidationError, match="matching rows"):
            validate_humanize_schema(survey, schema)


@pytest.mark.parametrize("limits", [
    {"min_non_neutral": 1}, {"neutral_option": "Other"}, {"neutral_option": "Neutral", "max_non_neutral": 3},
    {"neutral_option": "Neutral", "min_non_neutral": 1, "max_non_neutral": 0},
    {"neutral_option": "Neutral", "allow_partial": True}, {"neutral_option": "Neutral", "unique_columns": True},
])
def test_reject_invalid_matrix_limits(limits):
    from edsl import QuestionMatrix
    from edsl.questions.exceptions import QuestionCreationValidationError

    with pytest.raises(QuestionCreationValidationError):
        QuestionMatrix(question_name="test", question_text="Rate these", question_items=["A", "B"],
                       question_options=["Neutral", "Like"], **limits)


def test_cli_includes_live_and_archived_rating_maps(source, tmp_path):
    from tests.test_cli_qsf import invoke

    data, raw, files = source
    raw.update(Selector="LikeDislike",
               Answers={"1": {"Display": "Dislike"}, "2": {"Display": "Neutral"}, "3": {"Display": "Like"}})
    archive = dict(raw, QuestionID="QID3", DataExportTag="copy_map")
    data["SurveyElements"].append(dict(Element="SQ", PrimaryAttribute="QID3", Payload=archive))
    path = tmp_path / "ratings.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "ratings.ep", "--include-archived-questions",
                             "--graphic", "IM_map@2", str(tmp_path / "map.png"))
    assert result.exit_code == 0 and receipt["status"] == "ok", result.output
    live = receipt["data"]["region_ratings"]["feedback"]
    archive = receipt["data"]["archived_region_ratings"]["copy_map"]
    assert archive == {**live, "qid": "QID3"}
    assert live["regions"] == {"7": "East", "3": "West"}


def add_unused_labels(raw):
    raw["Regions"].reverse()
    raw["ChoiceOrder"] += ["8", "9"]
    raw["Choices"].update({"8": {"Display": "Old"}, "9": {"Display": "Unused"}})
    raw["Validation"] = {"Settings": {"Type": "None"}}


def test_cli_records_unused_labels_and_preserves_polygon_ids(source, tmp_path):
    from tests.test_cli_qsf import invoke

    data, raw, files = source
    add_unused_labels(raw)
    before = json.dumps(data)
    report = import_qsf(data, graphics=files)
    assert json.dumps(data) == before
    assert report.checkboxes["feedback"].choices == {"7": "East", "3": "West"}
    assert report.checkboxes["feedback"].encode(["West"])["selected"] == ["3"]
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey["feedback"].question_options == ["East", "West"]
    assert survey["feedback"].max_selections == 2
    validate_humanize_schema(survey, report.humanize_schema)
    assert any(d.feature == "HotSpotLabels" for d in report.diagnostics)
    path = tmp_path / "map.qsf"
    path.write_text(before)
    result, receipt = invoke(path, tmp_path / "map.ep", "--graphic", "IM_map@2", str(tmp_path / "map.png"))
    assert result.exit_code == 0, result.output
    assert receipt["data"]["hot_spot_labels"] == [dict(
        kind="hot_spot_labels", source_id="QID2", target="feedback", region_ids=["7", "3"],
        labels_without_regions={"8": "Old", "9": "Unused"},
    )]


@pytest.mark.parametrize("fault", ["gap", "duplicate", "default", "pipe", "score", "recode", "range", "empty", "description"])
def test_unresolved_hot_spot_regions_stay_under_review(source, fault):
    data, raw, files = source
    add_unused_labels(raw)
    if fault == "gap":
        raw["ChoiceOrder"] = [7, 8, 3, 9]
    elif fault == "duplicate":
        raw["Regions"][1] = raw["Regions"][0]
    elif fault == "default":
        raw["DefaultChoices"] = {"9": {"Value": 2}}
    elif fault == "pipe":
        data["SurveyElements"][1]["Payload"]["QuestionText"] = "${q://QID2/ChoiceGroup/SelectedChoices}"
    elif fault == "score":
        data["SurveyElements"].append(dict(Element="SCO", PrimaryAttribute="Scoring", Payload={"QID2": {"8": 2}}))
    elif fault == "recode":
        raw["RecodeValues"] = {"8": 10}
    elif fault == "range":
        raw["Validation"]["Settings"] = {"Type": "MinChoices", "MinChoices": "2"}
    elif fault == "empty":
        raw["Regions"] = []
    else:
        raw["Regions"][1]["Description"] = "Elsewhere"
    report = import_qsf(data, graphics=files)
    assert "feedback" not in report.survey.question_names
    assert not any(a.get("kind") == "hot_spot_labels" for a in report.assignments)


def counted_pair(source, *, separate=False, archived=False):
    from copy import deepcopy

    data, raw, files = source
    locator = "q://QID2/SelectedAnswerCount/2"
    test = dict(QuestionID="QID2", QuestionIsInLoop="no", QuestionIDFromLocator="QID2",
                ChoiceLocator=locator, LeftOperand=locator, Operator="EqualTo",
                RightOperand="1", LogicType="Question", Type="Expression")
    raw["Validation"] = {"Settings": {"Type": "CustomValidation", "CustomValidation": {
        "Logic": {"Type": "BooleanExpression", "0": {"Type": "If", "0": test}},
        "Message": {"subMessageID": "VE_ERROR", "messageID": "MS_hint"},
    }}}
    follow = dict(deepcopy(raw), QuestionID="QID3", DataExportTag="second")
    elements = data["SurveyElements"]
    blocks = elements[2]["Payload"]
    block = blocks[0]["BlockElements"]
    block[0].pop("SkipLogic")
    entry = {"Type": "Question", "QuestionID": "QID3"}
    if separate or archived:
        blocks.append({"ID": "BL_2", "Type": "Trash" if archived else "Standard", "BlockElements": [entry]})
        if not archived:
            elements[3]["Payload"]["Flow"].append({"Type": "Standard", "ID": "BL_2", "FlowID": "FL_3"})
    else:
        block.extend([{"Type": "Page Break"}, entry])
    elements.append(dict(Element="SQ", PrimaryAttribute="QID3", Payload=follow))
    return data, raw, follow, files


@pytest.mark.parametrize("mode", ["page", "block", "trash"])
def test_later_count_checks_the_owner_only(source, mode):
    data, raw, follow, files = counted_pair(source, separate=mode == "block", archived=mode == "trash")
    report = import_qsf(data, graphics=files, include_archived_questions=True)
    if mode == "trash":
        assert "second" not in report.survey.question_names
        report = report.archived_questions.carry_forward_blocks["QID3"]
    saved = Survey.from_dict(report.survey.to_dict())
    validate_humanize_schema(saved, report.humanize_schema)
    assert (saved["feedback"].min_selections, saved["feedback"].max_selections) == (1, 1)
    assert (saved["second"].min_selections, saved["second"].max_selections) == (0, 2)
    assert report.humanize_schema["questions"]["second"]["optional"]
    assert report.questions[-1]["hot_spot_count"] == {
        "source_id": "QID2", "count": 1, "message": {"subMessageID": "VE_ERROR", "messageID": "MS_hint"},
    }


@pytest.mark.parametrize("fault", ["different", "later", "hidden", "skip", "duplicate", "mismatch", "invalid", "extra"])
def test_unproved_prior_count_stays_unmapped(source, fault):
    data, raw, follow, files = counted_pair(source)
    block = data["SurveyElements"][2]["Payload"][0]["BlockElements"]
    group = follow["Validation"]["Settings"]["CustomValidation"]["Logic"]["0"]
    if fault == "different":
        group["0"]["RightOperand"] = "2"
    elif fault == "later":
        block[2], block[4] = block[4], block[2]
    elif fault == "hidden":
        raw["DisplayLogic"] = {"Type": "BooleanExpression"}
    elif fault == "skip":
        block[0]["SkipLogic"] = [dict(Condition="Selected", ChoiceLocator="q://QID1/SelectableChoice/3",
                                      SkipToDestination="QID3")]
    elif fault == "duplicate":
        block.append(dict(block[2]))
    elif fault == "mismatch":
        group["0"]["QuestionIDFromLocator"] = "QID3"
    elif fault == "invalid":
        group["0"]["RightOperand"] = "0"
    else:
        group["1"] = dict(group["0"], Conjunction="And")
    report = import_qsf(data, graphics=files)
    assert not next(r for r in report.questions if r["qid"] == "QID3")["edsl_names"]


@pytest.mark.parametrize("operator", ["Selected", "NotSelected"])
def test_hot_spot_feedback_uses_region_id(source, operator):
    data, raw, follow, files = counted_pair(source)
    locator = "q://QID2/SelectableChoice/3/2"
    follow["Validation"] = {"Settings": {"Type": "None"}}
    follow["DisplayLogic"] = {"Type": "BooleanExpression", "0": {"Type": "If", "0": dict(
        QuestionID="QID2", QuestionIsInLoop="no", ChoiceLocator=locator, LeftOperand=locator,
        LogicType="Question", Type="Expression", Operator=operator,
    )}}
    report = import_qsf(data, graphics=files)
    saved = Survey.from_dict(report.survey.to_dict())
    rule, = saved.rule_collection.applicable_rules(saved.question_names.index("second"), before_rule=True)
    assert rule.evaluate({"feedback": ["West"]}) == (operator == "NotSelected")
    assert rule.evaluate({"feedback": ["East"]}) == (operator == "Selected")


def test_cli_shows_region_count_owner(source, tmp_path):
    from tests.test_cli_qsf import invoke

    data, *_ = counted_pair(source, archived=True)
    path = tmp_path / "count.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "count.ep", "--include-archived-questions",
                             "--graphic", "IM_map@2", str(tmp_path / "map.png"))
    assert result.exit_code == 0, result.output
    rows = receipt["data"]["hot_spot_counts"]
    assert {(r["archive_block"], r["qid"]) for r in rows} == {
        (None, "QID2"), ("QID3", "QID2"), ("QID3", "QID3"),
    }
    assert all(r["source_id"] == "QID2" and r["count"] == 1 for r in rows)
