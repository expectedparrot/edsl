import pytest

from edsl import Survey, QuestionCheckboxMatrix
from edsl.interop.qsf import import_qsf
from edsl.invigilators.question_template_replacements_builder import QuestionTemplateReplacementsBuilder
from tests.surveys.test_qsf_picture_options import pictures


def grid(tmp_path):
    data, files = pictures(tmp_path)
    data["SurveyElements"][2]["Payload"][0]["BlockElements"][0].pop("SkipLogic")
    raw = data["SurveyElements"][1]["Payload"]
    image = '<img src="https://school.qualtrics.com/CP/Graphic.php?IM=IM_a" style="width:18px;height:55px;" />'
    raw.update(
        QuestionType="Matrix", Selector="Profile", SubSelector="MultipleAnswer",
        Choices={"7": {"Display": "A"}, "3": {"Display": "&nbsp;"}},
        AnswerOrder=[5, 2], AnswerRandomization={"Type": "All"},
        Answers={
            "3": {"5": {"Display": "23"}, "2": {"Display": image}},
            "7": {"5": {"Display": image}, "2": {"Display": image}},
        },
    )
    return data, raw, files


def test_repeated_picture_keys_follow_both_shuffles(tmp_path):
    data, _, files = grid(tmp_path)
    report = import_qsf(data, graphics=files)
    survey = Survey.from_dict(report.survey.to_dict())
    q = survey["consent"]
    assert q.question_items == ["row_7", "row_3"] and q.randomize_items
    assert q.question_options == ["column_5", "column_2"]
    assert survey.questions_to_randomize == ["consent"]
    assert q.item_labels == {"row_7": "A", "row_3": ""}
    field = "qsf_graphic_IM_a"
    image = [{"field": field, "width": 18, "height": 55}]
    assert q.cell_content == {
        "row_3": {"column_5": ["23"], "column_2": image},
        "row_7": {"column_5": image, "column_2": image},
    }
    scenario, = report.scenario_list
    assert list(scenario) == [field]
    builder = QuestionTemplateReplacementsBuilder(
        question=q, scenario=scenario, prior_answers_dict={}, agent=None
    )
    assert builder.question_file_keys() == [field]
    q._validate_answer({"answer": {"row_3": [], "row_7": ["column_2", "column_5"]}})


@pytest.mark.parametrize("problem", ["missing", "ragged", "script", "piped", "validation", "order"])
def test_bad_cell_or_metadata_leaves_no_partial_question(tmp_path, problem):
    data, raw, files = grid(tmp_path)
    if problem == "missing":
        files.clear()
    elif problem == "ragged":
        del raw["Answers"]["3"]["5"]
    elif problem == "script":
        raw["Answers"]["3"]["5"]["Display"] = "<script>1</script>"
    elif problem == "piped":
        raw["Answers"]["3"]["5"]["Display"] = "${e://Field/sample}"
    elif problem == "validation":
        raw["Validation"] = {"Settings": {"Type": "CustomValidation"}}
    else:
        raw["AnswerRandomization"]["TotalRandSubset"] = 1
    report = import_qsf(data, graphics=files)
    assert "consent" not in report.survey.question_names
    assert not report.scenario_list
    assert any(d.feature == "Matrix" for d in report.diagnostics)


@pytest.mark.parametrize("content", [
    {}, {"r": {"a": ["x"]}}, {"r": {"a": ["x"], "b": []}},
    {"r": {"a": ["{{ agent.name }}"], "b": ["y"]}},
    {"r": {"a": [{"field": "_private"}], "b": ["y"]}},
])
def test_static_cells_must_cover_both_axes(content):
    from edsl.questions.exceptions import QuestionCreationValidationError, QuestionValueError

    with pytest.raises((QuestionCreationValidationError, QuestionValueError)):
        QuestionCheckboxMatrix(question_name="marks", question_text="Mark symbols",
                               question_items=["r"], question_options=["a", "b"], cell_content=content)


def practice(tmp_path):
    data, raw, files = grid(tmp_path)
    group = {"Type": "If"}
    for i, (row, column) in enumerate([("7", "5"), ("3", "5"), ("7", "2"), ("3", "2")]):
        loc = f"q://QID1/SelectableChoice/{row}/{column}"
        group[str(i)] = dict(
            Type="Expression", LogicType="Question", QuestionID="QID1", QuestionIDFromLocator="QID1",
            ChoiceLocator=loc, LeftOperand=loc, Operator="Selected" if row == "7" else "NotSelected",
            **({"Conjuction": "And"} if i else {}),
        )
    raw["Validation"] = {"Settings": {
        "Type": "CustomValidation", "ForceResponse": "OFF", "ForceResponseType": "ON",
        "CustomValidation": {"Logic": {"Type": "BooleanExpression", "0": group},
                             "Message": {"messageID": "MS_example"}},
    }}
    return data, raw, files, group


@pytest.mark.parametrize("order", ["All", "None"])
def test_profile_validation_uses_keys_even_for_identical_images(tmp_path, order):
    data, raw, files, _ = practice(tmp_path)
    raw["AnswerRandomization"] = {"Type": order}
    report = import_qsf(data, graphics=files)
    assert report.questions[0]["profile_message"] == {"messageID": "MS_example"}
    saved = Survey.from_dict(report.survey.to_dict())
    assert ("consent" in saved.questions_to_randomize) == (order == "All")
    q = saved["consent"]
    assert q.exact_selections == {"row_7": ["column_5", "column_2"], "row_3": []}
    q._validate_answer(q._simulate_answer())
    model = q.create_response_model()
    model(answer={"row_3": [], "row_7": ["column_2", "column_5"]})
    with pytest.raises(ValueError, match="check your selections"):
        model(answer={"row_3": ["column_2"], "row_7": ["column_5"]})
    with pytest.raises(ValueError, match="check your selections"):
        model(answer={"row_3": [], "row_7": []})


@pytest.mark.parametrize("problem", ["omitted", "duplicate", "different_qid", "or", "wrong_key", "all_blank"])
def test_partial_or_ambiguous_practice_keys_require_review(tmp_path, problem):
    data, _, files, group = practice(tmp_path)
    if problem == "omitted":
        del group["2"]
    elif problem == "duplicate":
        group["1"] = group["3"]
    elif problem == "different_qid":
        group["3"]["QuestionID"] = "QID2"
    elif problem == "or":
        group["2"]["Conjuction"] = "Or"
    elif problem == "wrong_key":
        group["0"]["ChoiceLocator"] = group["3"]["LeftOperand"]
    else:
        for index in range(4):
            group[str(index)]["Operator"] = "NotSelected"
    assert "consent" not in import_qsf(data, graphics=files).survey.question_names


@pytest.mark.parametrize("key", [{}, {"a": []}, {"a": ["x", "x"]}, {"a": ["z"]}, {"b": ["y"]}, {"a": "x"}])
def test_invalid_matrix_answer_key_is_rejected(key):
    from edsl.questions.exceptions import QuestionCreationValidationError

    with pytest.raises(QuestionCreationValidationError, match="exact_selections"):
        QuestionCheckboxMatrix("practice", "Check", ["a"], ["x", "y"], exact_selections=key)
