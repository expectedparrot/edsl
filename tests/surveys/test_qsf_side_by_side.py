import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from edsl.questions.exceptions import QuestionAnswerValidationError
from tests.surveys.test_qsf_import import instrument


def table():
    data = instrument()
    raw = data["SurveyElements"][0]["Payload"]
    rows = {"3": {"Display": "First"}, "6": {"Display": "Second"}}
    col = {
        "QuestionID": "QID2#4",
        "DataExportTag": "feedback#4",
        "QuestionType": "Matrix",
        "Selector": "Likert",
        "SubSelector": "SingleAnswer",
        "QuestionText": "<b>How often?</b>",
        "Choices": rows,
        "Answers": {"1": {"Display": "Always"}, "7": {"Display": "Never"}},
        "AnswerOrder": [7, 1],
        "RecodeValues": {"7": "0", "1": "-5"},
        "ChoiceDataExportTags": {"3": "first_row"},
    }
    raw.update(
        QuestionType="SBS",
        Selector="SBSMatrix",
        QuestionText="Habits",
        Choices=rows,
        ChoiceOrder=[6, 3],
        NumberOfQuestions=1,
        AdditionalQuestions={"4": col},
    )
    return data, raw, col


@pytest.mark.parametrize("required", [True, False])
def test_roundtrip_column_labels_response_domain_and_export_codes(required):
    data, raw, col = table()
    col["Validation"] = {"Settings": {"ForceResponse": "ON" if required else "OFF"}}
    raw["Randomization"] = {"Type": "All", "Advanced": None, "TotalRandSubset": ""}
    r = import_qsf(data)
    native = Survey.from_dict(r.survey.to_dict()).questions[-1]
    assert native.question_text == "Habits\nHow often?"
    assert native.question_items == ["Second", "First"] and native.randomize_items
    assert native.question_options == ["Never", "Always"]
    mapping = r.side_by_side[native.question_name]
    assert mapping["qid"] == "QID2#4" and mapping["export_tag"] == "feedback#4"
    assert mapping["rows"] == {"6": "Second", "3": "First"}
    assert mapping["row_export_tags"] == {"3": "first_row"}
    assert mapping["choices"] == {"7": "Never", "1": "Always"}
    assert mapping["recodes"] == {"7": "0", "1": "-5"}
    assert native.allow_partial is not required
    response = {"answer": {"First": "Always"}}
    if required:
        with pytest.raises(QuestionAnswerValidationError):
            native._validate_answer(response)
    else:
        assert native._validate_answer(response)["answer"] == response["answer"]


@pytest.mark.parametrize(
    "change",
    [
        "extra_column",
        "missing_column",
        "row_order",
        "answers",
        "script",
        "template",
        "custom_validation",
        "different_rows",
        "contradictory_validation",
    ],
)
def test_incomplete_or_customized_table_is_not_counted(change):
    data, raw, col = table()
    if change == "extra_column":
        raw["AdditionalQuestions"]["9"] = dict(col)
        raw["NumberOfQuestions"] = 2
    elif change == "missing_column":
        raw["NumberOfQuestions"] = 2
    elif change == "row_order":
        raw["ChoiceOrder"] = [3, 3]
    elif change == "answers":
        col["Answers"]["1"]["DisplayLogic"] = {"Type": "BooleanExpression"}
    elif change == "script":
        col["QuestionJS"] = "calculateValue()"
    elif change == "template":
        col["QuestionText"] = "{{ respondent.answer }}"
    elif change == "custom_validation":
        raw["Validation"] = {"Settings": {"Type": "CustomValidation"}}
    elif change == "different_rows":
        col["Choices"] = {"7": {"Display": "extra"}}
    else:
        raw["Validation"] = {"Settings": {"ForceResponse": "ON"}}
        col["Validation"] = {"Settings": {"ForceResponse": "OFF"}}
    r = import_qsf(data)
    assert r.survey.question_names == ["consent"]
    assert not r.side_by_side
    assert any(d.source_id == "QID2" and d.feature == "SBS" for d in r.diagnostics)


def test_archived_matrix_keeps_the_column_crosswalk():
    data, _, _ = table()
    data["SurveyElements"][2]["Payload"][0]["BlockElements"].pop()
    r = import_qsf(data, include_archived_questions=True)
    assert not r.side_by_side
    assert r.archived_questions.side_by_side["feedback"]["qid"] == "QID2#4"
    assert r.archived_questions.survey.questions[0].question_type == "matrix"


def test_mixed_table_keeps_independent_cells_and_nested_export_keys():
    from copy import deepcopy

    data, raw, first = table()
    second = deepcopy(first)
    second.update(
        QuestionID="QID2#9",
        DataExportTag="feedback#9",
        Selector="TE",
        SubSelector="Medium",
        QuestionText="Distance",
        Answers={"5": {"Display": "km"}},
        AnswerOrder=[5],
        RecodeValues={},
        Validation={
            "Settings": {
                "Type": "ContentType",
                "ContentType": "ValidNumber",
                "ForceResponse": "ON",
            }
        },
    )
    raw.update(NumberOfQuestions=2, AdditionalQuestions={"4": first, "9": second})
    report = import_qsf(data)
    q = report.survey.questions[-1]
    assert q.question_type == "side_by_side" and q.question_items == ["Second", "First"]
    assert [c["key"] for c in q.question_columns] == ["4", "9"]
    assert q.question_columns[1]["fields"] == [{"key": "5", "label": "km"}]
    answer = {"First": {"9": {"5": 0}}, "Second": {"4": "Never", "9": {"5": 1.5}}}
    assert q._validate_answer({"answer": answer})["answer"] == answer
    mapping = report.side_by_side[q.question_name]["columns"]
    assert (
        mapping["9"]["export_tag"] == "feedback#9"
        and mapping["4"]["recodes"]["7"] == "0"
    )


def test_request_whole_optional_table_only_when_columns_agree():
    from edsl.coop.coop_humanize_schema import validate_humanize_schema, HumanizeSchemaValidationError

    data, raw, col = table()
    second = dict(col, QuestionID="QID2#9", DataExportTag="feedback#9", QuestionText="Where?")
    raw.update(NumberOfQuestions=2, AdditionalQuestions={"4": col, "9": second},
               Randomization={"Type": "None", "EvenPresentation": True})
    col["Validation"] = {"Settings": {"ForceResponse": "RequestResponse"}}
    assert any(d.feature == "RequestResponse" for d in import_qsf(data).diagnostics)
    second["Validation"] = col["Validation"]
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    q = survey.questions[-1]
    assert q.question_type == "side_by_side"
    assert report.humanize_schema["questions"][q.question_name] == {"optional": True, "request_response": True}
    validate_humanize_schema(survey, report.humanize_schema)
    q.question_columns[0]["required"] = True
    with pytest.raises(HumanizeSchemaValidationError, match="required columns"):
        validate_humanize_schema(survey, report.humanize_schema)


def picture_table(tmp_path):
    from PIL import Image
    from edsl import FileStore

    data, raw, col = table()
    images = {}
    for key, color in (("IM_left", "red"), ("IM_right", "blue")):
        path = tmp_path / (key + ".png")
        Image.new("RGB", (2, 3), color).save(path)
        images[key, ""] = FileStore(str(path))
    left = '<img alt="First" width="80" src="https://example.qualtrics.com/CP/Graphic.php?IM=IM_left">'
    right = '<img height="70" src="https://example.qualtrics.com/CP/Graphic.php?IM=IM_right" />'
    raw.update(QuestionText="Compare " + left + " to " + right, NumberOfQuestions=2)
    col["QuestionText"] = right + "</div>"
    raw["AdditionalQuestions"]["9"] = dict(col, QuestionID="QID2#9", QuestionText="<b>Other</b>" + left)
    return data, raw, images


@pytest.mark.parametrize("archived", [False, True])
def test_table_pictures_share_files_and_keep_column_keys(tmp_path, archived):
    from copy import deepcopy
    from edsl import ScenarioList
    from edsl.coop.coop_humanize_schema import validate_humanize_schema
    from edsl.coop.exceptions import HumanizeSchemaValidationError

    data, _, images = picture_table(tmp_path)
    if archived:
        data["SurveyElements"][2]["Payload"][0]["BlockElements"].pop()
    original = deepcopy(data)
    report = import_qsf(data, graphics=images, include_archived_questions=True)
    assert data == original
    package = report.archived_questions if archived else report
    survey = Survey.from_dict(package.survey.to_dict())
    row = ScenarioList.from_dict(package.scenario_list.to_dict())[0]
    item = survey["feedback"]
    assert item.question_type == "side_by_side"
    assert [c["key"] for c in item.question_columns] == ["4", "9"]
    assert "https:" not in item.question_text
    for key, _ in images:
        field = "qsf_graphic_" + key
        assert item.question_text.count("scenario." + field) == 2
        assert row[field].base64_string == images[key, ""].base64_string
    options = deepcopy(package.humanize_schema)
    validate_humanize_schema(survey, options)
    entry = options["questions"]["feedback"]
    assert entry["prompt_content"][1]["width"] == 80
    headers = entry["column_content"]
    assert headers["4"] == [{"tag": "img", "field": "qsf_graphic_IM_right", "height": 70}]
    assert headers["9"][-1]["field"] == "qsf_graphic_IM_left"
    headers["invalid"] = headers.pop("4")
    with pytest.raises(HumanizeSchemaValidationError, match="column keys"):
        validate_humanize_schema(survey, options)


@pytest.mark.parametrize("change", ["missing", "script", "dynamic", "bad_attributes", "invalid_axis"])
def test_failed_table_never_leaks_partial_files(tmp_path, change):
    data, raw, images = picture_table(tmp_path)
    col = raw["AdditionalQuestions"]["9"]
    if change == "missing":
        images.pop(("IM_left", ""))
    elif change == "script":
        col["QuestionText"] += "<script>bad()</script>"
    elif change == "dynamic":
        col["QuestionText"] += "${e://Field/unknown}"
    elif change == "bad_attributes":
        col["QuestionText"] = col["QuestionText"].replace("<img", '<img onerror="bad()"')
    else:
        col["Answers"] = {}
    report = import_qsf(data, graphics=images)
    assert not report.side_by_side
    assert not report.scenario_list
    assert "feedback" not in report.humanize_schema["questions"]


@pytest.mark.parametrize("switch", [None, False, True])
def test_entire_table_replays_one_row_order_in_model_and_validation(switch):
    import random
    from edsl.invigilators.question_item_processor import QuestionItemProcessor
    from edsl.runner.question_resolution import resolve_question_data
    from edsl.surveys.option_draw import draw_row_seeds, replay_row_draw

    data, raw, col = table()
    raw["AdditionalQuestions"]["9"] = dict(col, QuestionID="QID2#9", SubSelector="MultipleAnswer")
    raw.update(NumberOfQuestions=2, Randomization={"Type": "All", "Advanced": None, "TotalRandSubset": ""})
    if switch is not None:
        raw["Randomization"].update(ConsistentScaleReversal=switch, EvenPresentation=False)
    result = import_qsf(data)
    assert not any(d.feature == "Randomization" for d in result.diagnostics)
    survey = Survey.from_dict(result.survey.to_dict())
    item = survey["feedback"]
    rng = random.Random(7)
    seen = set()
    for _ in range(12):
        seed = draw_row_seeds(survey.questions, rng=rng)["feedback"]
        expected = replay_row_draw(["Second", "First"], [], seed)
        shown = QuestionItemProcessor({}, {}).get_question_items(dict(item.to_dict(), item_randomization_seed=seed))
        resolved = resolve_question_data(item.to_dict(), {}, {}, item_randomization_seed=seed)
        assert shown == expected == resolved["question_items"]
        assert [c["key"] for c in resolved["question_columns"]] == ["4", "9"]
        assert item.question_items == ["Second", "First"]
        seen.add(tuple(shown))
    assert len(seen) == 2
    answers = {"First": {"4": "Always", "9": ["Never"]}, "Second": {"4": "Never"}}
    assert item._validate_answer({"answer": answers})["answer"] == answers


@pytest.mark.parametrize("setting", [
    {"EvenPresentation": True}, {"Advanced": {"RandomSubSet": ["3"]}}, {"TotalRandSubset": "1"},
])
def test_full_row_shuffle_cannot_erase_a_sample_or_balancing_request(setting):
    data, raw, col = table()
    raw["AdditionalQuestions"]["9"] = dict(col, QuestionID="QID2#9")
    raw.update(NumberOfQuestions=2, Randomization={"Type": "All", **setting})
    assert not import_qsf(data).side_by_side
