import json

from edsl import FileStore, ScenarioList
from edsl.interop.qsf import import_qsf
from test_qsf_import import instrument


def graphic_source(subselector="WTXB"):
    data = instrument()
    q = data["SurveyElements"][0]["Payload"]
    q.update(QuestionType="DB", Selector="GRB", SubSelector=subselector, QuestionText="Look below.",
             Graphics="IM_abc", GraphicsDescription="Map [A]", GraphicVersion=2)
    return data


def test_versioned_display_graphic_round_trip(tmp_path):
    from PIL import Image

    path = tmp_path / "map.png"
    Image.new("RGB", (3, 2), "red").save(path)
    image = FileStore(str(path))
    files = {("IM_abc", "2"): image}
    data = graphic_source()
    # The descriptive element is also referenced outside the live flow.
    archived = dict(data["SurveyElements"][0]["Payload"], QuestionID="QID3", DataExportTag="archive_map",
                    SubSelector="WOTXB")
    data["SurveyElements"].append(dict(Element="SQ", PrimaryAttribute="QID3", Payload=archived))
    report = import_qsf(data, graphics=files, include_archived_questions=True)
    for package, name, prefix in ((report, "feedback", "Look below.\n\n"),
                                  (report.archived_questions, "archive_map", "")):
        text = package.survey[name].question_text
        assert text == prefix + r"![Map \[A\]]({{ scenario.qsf_graphic_IM_abc_2 }})"
        assert package.scenario_list_method == "single_scenario"
        rows = ScenarioList.from_dict(json.loads(json.dumps(package.scenario_list.to_dict())))
        assert rows[0]["qsf_graphic_IM_abc_2"].base64_string == image.base64_string
        assert rows[0]["qsf_graphic_IM_abc_2"].mime_type == "image/png"


def test_missing_or_wrong_version_keeps_question_in_review():
    data = graphic_source()
    report = import_qsf(data, graphics={("IM_abc", "1"): None})
    assert report.questions[-1]["edsl_names"] == []
    assert report.scenario_list is None


def test_unconfigured_graphic_only_slot_keeps_its_position():
    data = graphic_source("WOTXB")
    q = data["SurveyElements"][0]["Payload"]
    del q["Graphics"], q["GraphicsDescription"], q["GraphicVersion"]
    q["QuestionText"] = "Click to write the question text"
    report = import_qsf(data)
    assert report.survey.question_names == ["consent", "feedback"]
    assert report.survey["feedback"].question_text == "\u00a0"
    assert report.scenario_list is None
    q["QuestionText"] = '<img src="https://example.org/map.png">'
    assert import_qsf(data).questions[-1]["edsl_names"] == []
