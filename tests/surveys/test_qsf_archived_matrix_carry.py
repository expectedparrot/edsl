"""Deleted Likert grids retain their row and column identities across restoration."""

from copy import deepcopy
import json

from click.testing import CliRunner
import pytest

from edsl import Agent, QuestionMatrix, Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf, restore_matrix_carry
from edsl.questions.exceptions import QuestionCreationValidationError, QuestionValueError
from edsl.runner.question_resolution import resolve_question_data
from tests.surveys.test_qsf_native_randomization import instrument


def study():
    data = instrument([["20"], ["21", "22", "23"]])
    source, missing, copied, piped, blocks, flow = [e["Payload"] for e in data["SurveyElements"]]
    flow["Flow"].pop()
    blocks[1]["Type"] = "Trash"
    for idx, q in enumerate([source, missing, copied, piped]):
        q.update(QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
                 DataExportTag=f"grid{idx}", QuestionText="Choose one",
                 Validation={"Settings": {"Type": "None", "ForceResponse": "OFF"}},
                 Randomization={"Type": "All"}, RecodeValues={"5": "1", "2": "2"},
                 Answers={"2": {"Display": "Yes"}, "5": {"Display": "No"}}, AnswerOrder=[5, 2],
                 Choices=[], ChoiceOrder=[])
    source.update(Choices={"7": {"Display": "Tree"}, "4": {"Display": "Road"}}, ChoiceOrder=[4, 7])
    missing.update(ChoiceDataExportTags={"x7": "first", "x4": "second"},
                   DynamicChoices=dict(Type="Dynamic", DynamicType="ChoiceGroup",
                                       Locator="q://undefined/ChoiceGroup/undefined"))
    copied.update(DynamicAnswers=dict(Type="Dynamic", DynamicType="ChoiceGroup",
                                      Locator="q://QID20/ChoiceGroup/SelectedAnswers"))
    copied["RecodeValues"].update(x5="3", x2="4")
    piped.update(Choices={"4": {"Display": "Was ${q://QID20/ChoiceGroup/SelectedAnswers/7}"},
                          "2": {"Display": "Other"}}, ChoiceOrder=[2, 4],
                 Answers=[], AnswerOrder=[], RecodeValues={"x2": "4", "x5": "3"})
    return data


def restored(data):
    report = import_qsf(data, include_archived_questions=True)
    return json.loads(json.dumps(report.archived_questions.matrix_carry_templates))


def test_piped_row_follows_original_id_and_column_ids_survive():
    data = study()
    original = deepcopy(data)
    templates = restored(data)
    assert set(templates) == {"QID21", "QID22", "QID23"}
    assert templates["QID21"]["source"] is None
    rows = restore_matrix_carry(templates["QID21"], displayed_rows_from=data["SurveyElements"][0]["Payload"])
    assert rows.survey["followup"].item_labels == {"row_x4": "Road", "row_x7": "Tree"}
    pair = restore_matrix_carry(templates["QID23"], columns={"x5": "Low", "x2": "High"})
    follow = Survey.from_dict(pair.survey.to_dict())["followup"]
    assert follow.randomize_items and follow.allow_partial
    for answers, suffix in [({}, ""), ({"Tree": "Yes", "Road": "No"}, "Yes"), ({"Road": "No"}, "")]:
        rendered = follow.render({"grid0": {"answer": answers}})
        resolved = resolve_question_data(follow.to_dict(), {"grid0": answers}, {}, item_randomization_seed=4)
        assert rendered.item_labels == resolved["item_labels"] == {"row_4": "Was " + suffix, "row_2": "Other"}
        assert rendered.question_options == ["column_x5", "column_x2"]
    assert data == original and restored(data) == templates


def test_duplicate_headings_kept_distinct_when_replaying_and_editing():
    template = restored(study())["QID22"]
    package = restore_matrix_carry(template, rows={"4": "Tree", "7": "Road"}, column_order=["x2", "2", "5", "x5"])
    survey = Survey.from_dict(package.survey.to_dict())
    grid = survey["followup"]
    for answers, expected in [({}, ["2", "5"]), ({"Tree": "Yes", "Road": "Yes"}, ["x2", "2", "5"]),
                              ({"Road": "No"}, ["2", "5", "x5"])]:
        rendered = grid.render({"grid0": {"answer": answers}})
        resolved = resolve_question_data(grid.to_dict(), {"grid0": answers}, {}, item_randomization_seed=7)
        keys = ["column_" + k for k in expected]
        assert resolved["question_options"] == rendered.question_options == keys
        assert resolved["column_labels"] == rendered.column_labels == {k: grid.column_labels[k] for k in keys}
        assert rendered.question_html_content.count("Yes") == expected.count("2") + expected.count("x2")
    assert package.recodes["column_2"] == "2" and package.recodes["column_x2"] == "4"

    seen = []

    def answer_question_directly(self, question, scenario):
        if question.question_name == "grid0":
            return {"Tree": "Yes", "Road": "Yes"}
        seen.append(question.column_labels)
        return {"row_4": "column_2", "row_7": "column_x2"}

    agent = Agent()
    agent.add_direct_question_answering_method(answer_question_directly)
    results = survey.by(agent).run(disable_remote_inference=True, disable_remote_cache=True)
    assert seen == [{"column_x2": "Yes", "column_2": "Yes", "column_5": "No"}]
    assert results.select("answer.followup").to_list() == [{"row_4": "column_2", "row_7": "column_x2"}]


@pytest.mark.parametrize("case", ["unknown", "live", "duplicate", "code", "logic", "missing_row", "subset", "hidden"])
def test_reject_unresolved_or_active_grids(case):
    data = study()
    source, _, child, _, blocks, flow = [e["Payload"] for e in data["SurveyElements"]]
    if case == "unknown":
        child["DynamicAnswers"]["Locator"] = "q://QID99/ChoiceGroup/SelectedAnswers"
    elif case == "live":
        blocks[1]["Type"] = "Standard"
        flow["Flow"].append({"Type": "Block", "ID": "BL_1", "FlowID": "FL_1"})
    elif case == "duplicate":
        blocks[1]["BlockElements"].append(blocks[1]["BlockElements"][1])
    elif case == "code":
        child["RecodeValues"].pop("x2")
    elif case == "logic":
        child["DisplayLogic"] = {"Type": "BooleanExpression"}
    elif case == "missing_row":
        source["ChoiceOrder"].pop()
    elif case == "subset":
        child["Randomization"]["TotalRandSubset"] = 1
    else:
        child["DataVisibility"] = {"Hidden": True}
    assert "QID22" not in restored(data)


def test_require_explicit_bindings():
    templates = restored(study())
    for template in templates.values():
        with pytest.raises(ValueError):
            restore_matrix_carry(template)
    with pytest.raises(ValueError):
        restore_matrix_carry(templates["QID22"], rows={"1": "A", "2": "B"}, column_order=["2", "2", "x2", "5"])
    with pytest.raises(ValueError):
        restore_matrix_carry(templates["QID23"], columns={"1": "Low", "2": "High"})


def test_matrix_labels_reject_invalid_bank_and_hidden_column_keys():
    base = dict(question_name="grid", question_text="Rate", question_items=["A", "B"])
    with pytest.raises(QuestionCreationValidationError):
        QuestionMatrix(**base, question_options=["x", "y"], column_labels={"x": "X"})
    question = QuestionMatrix(**base, question_options="{{ scenario.keys_to_show }}", column_labels={"x": "X", "y": "Y"})
    for bad in [["x", "z"], ["x", "x"], []]:
        with pytest.raises(QuestionValueError):
            question.render({"scenario": {"keys_to_show": bad}}, return_dict=True)


def test_cli_shows_review_inputs(tmp_path):
    path = tmp_path / "survey.qsf"
    path.write_text(json.dumps(study()))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--include-archived-questions", "--output", str(tmp_path / "survey.ep")
    ])
    assert result.exit_code == 0, result.output[:300]
    review = json.loads(result.output)["data"]["matrix_carry_restoration"]
    assert review["QID21"]["mode"] == "missing_row_source"
    assert review["QID22"]["column_ids"] == ["5", "2", "x5", "x2"]
    assert review["QID23"]["source_id"] == "QID20"
