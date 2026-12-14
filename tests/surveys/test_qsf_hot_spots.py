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
        raw["DefaultChoices"] = {"3": {"Value": "2"}}
    elif reason == "duplicate":
        raw["Regions"][1] = raw["Regions"][0]
    elif reason == "coordinate":
        raw["Regions"][0]["Shapes"][0][0]["X"] = 201
    else:
        raw["Regions"][0]["Shapes"][0][2]["Y"] = 0
    report = import_qsf(data, graphics=files)
    assert not report.questions[-1]["edsl_names"]
    assert report.scenario_list is None
