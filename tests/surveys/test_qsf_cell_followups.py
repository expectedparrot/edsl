"""Row identities survive separate block and table shuffles."""

import json

import pytest
from click.testing import CliRunner

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from edsl.questions.exceptions import QuestionAnswerValidationError
from tests.surveys.test_qsf_native_randomization import instrument, randomizer


def condition(row):
    path = f"q://QID1/SelectableChoice/{row}/8"
    test = dict(Type="Expression", LogicType="Question", Operator="Selected",
                QuestionID="QID1", QuestionIDFromLocator="QID1", ChoiceLocator=path,
                LeftOperand=path)
    return {"Type": "BooleanExpression", "0": {"Type": "If", "0": test}}


def example():
    data = instrument([["1"], ["2"], ["3"], ["4"], ["5"]])
    first, _, third, _, fifth, blocks, root = data["SurveyElements"]
    first["Payload"].update(
        DataExportTag="seen", QuestionType="Matrix", Selector="Likert", SubSelector="MultipleAnswer",
        Choices={"7": {"Display": "Apple"}, "9": {"Display": "Pear"}}, ChoiceOrder=[9, 7],
        Answers={"8": {"Display": "Tried"}, "6": {"Display": "Bought"}}, AnswerOrder=[6, 8],
        Randomization={"Type": "All"},
    )
    rows = {"2": dict(Display="Apples", DisplayLogic=condition(7)),
            "4": dict(Display="Pears", DisplayLogic=condition(9))}
    third["Payload"].update(
        DataExportTag="price", QuestionType="Matrix", Selector="TE", SubSelector="Short",
        Choices=rows, ChoiceOrder=[2, 4], Randomization={"Type": "All"},
        Answers={"3": {"Display": "Price"}}, AnswerOrder=[3],
        Validation={"Settings": dict(Type="ContentType", ContentType="ValidNumber",
                                     ForceResponse="RequestResponse")},
    )
    column = dict(QuestionID="QID5#1", QuestionType="Matrix", Selector="Likert",
                  SubSelector="MultipleAnswer", Choices=rows, QuestionText="Where?",
                  Answers={"3": {"Display": "Home"}, "4": {"Display": "Work"}})
    fifth["Payload"].update(DataExportTag="where", QuestionType="SBS", Selector="SBSMatrix",
                            Choices=rows, ChoiceOrder=[2, 4], Randomization={"Type": "All"},
                            NumberOfQuestions=1, AdditionalQuestions={"1": column})
    blocks["Payload"][-1]["Type"] = "Trash"
    flow = root["Payload"]["Flow"]
    flow[:] = [randomizer(flow[:2], name="first"), randomizer(flow[2:4], name="second")]
    return data


def test_submitted_ids_control_rows_and_numeric_validation():
    r = import_qsf(example(), include_archived_questions=True)
    s = Survey.from_dict(r.survey.to_dict())
    item = s["price"]
    assert item.randomize_items and r.response_reminders["price"]
    assert item.question_columns[0]["kind"] == "number"
    skip, = [rule for rule in s.rule_collection if rule.before_rule
             and rule.current_q == s.question_names.index("price")]
    for answer, keys in [
        ({}, []), ({"Apple": ["Bought"]}, []), ({"Pear": ["Tried"]}, ["row_4"]),
        ({"Pear": ["Tried"], "Apple": ["Tried"]}, ["row_2", "row_4"]),
    ]:
        assert bool(skip.evaluate({"seen.answer": answer})) == (not keys)
        if keys:
            ctx = {"seen": {"answer": answer}}
            assert item.render(ctx).question_items == keys
            assert r.archived_questions.survey["where"].render(ctx).question_items == keys
    shown = item.render({"seen": {"answer": {"Pear": ["Tried"]}}})
    shown._validate_answer({"answer": {"row_4": {"entry": {"3": 2.5}}}})
    for row, value in (("row_2", 1), ("row_4", "invalid")):
        with pytest.raises(QuestionAnswerValidationError):
            shown._validate_answer({"answer": {row: {"entry": {"3": value}}}})
    archived, = r.archived_questions.questions
    assert archived["cell_followup"]["skip_if_empty"] == skip.expression


def test_unconditional_row_survives_no_selections():
    data = example()
    del data["SurveyElements"][2]["Payload"]["Choices"]["2"]["DisplayLogic"]
    r = import_qsf(data)
    assert r.survey["price"].render({"seen": {"answer": {}}}).question_items == ["row_2"]
    assert next(row for row in r.questions if row["qid"] == "QID3")["cell_followup"]["skip_if_empty"] is None


@pytest.mark.parametrize("fault", ["locator", "missing", "in_page", "validation", "order", "draw"])
def test_unverified_sources_are_not_used(fault):
    data = example()
    target = data["SurveyElements"][2]["Payload"]
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    logic = target["Choices"]["2"]["DisplayLogic"]
    if fault == "locator":
        logic["0"]["0"]["QuestionIDFromLocator"] = "QID2"
    elif fault == "missing":
        target["Choices"]["2"]["DisplayLogic"] = condition(12)
    elif fault == "in_page":
        logic["inPage"] = True
    elif fault == "validation":
        target["Validation"]["Settings"]["Max"] = 8
    elif fault == "order":
        flow.reverse()
    else:
        flow[0]["SubSet"] = 1
    r = import_qsf(data)
    assert not any(x.get("cell_followup") for x in r.questions)
    assert any(x.source_id == "QID3" and x.feature == "DisplayLogic" for x in r.diagnostics)


def test_cli_keeps_archive_sources_separate(tmp_path):
    path, report = tmp_path / "sample.qsf", tmp_path / "report.json"
    path.write_text(json.dumps(example()))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--output", str(tmp_path / "sample.ep"),
        "--report", str(report), "--include-archived-questions",
    ])
    assert result.exit_code == 0, result.output
    rows = json.loads(result.stdout)["data"]["cell_followups"]
    assert rows == json.loads(report.read_text())["cell_followups"]
    assert [(r["target"], r["archived"]) for r in rows] == [("price", False), ("where", True)]
    assert [r["entry_kind"] for r in rows] == ["number", None]
    assert all(r["cells"]["2"] == ["QID1", "7", "8"] for r in rows)


def text_grid():
    data = instrument([["1", "3"]])
    source, target, blocks, _ = data["SurveyElements"]
    first, _, third, *_ = example()["SurveyElements"]
    source.update(first)
    source["Payload"]["SubSelector"] = "SingleAnswer"
    target.update(third)
    target["Payload"].update(
        DataExportTag="details", SubSelector="Long",
        Answers={"3": {"Display": "Minutes"}, "7": {"Display": "Contact"}},
        AnswerOrder=[7, 3], Validation={"Settings": dict(Type="None", ForceResponse="ON")},
    )
    blocks["Payload"][0]["BlockElements"].insert(1, {"Type": "Page Break"})
    return data


def test_same_block_selected_rows_keep_required_text_fields_after_edits():
    r = import_qsf(text_grid())
    binding = r.questions[1]["cell_followup"]
    assert binding["entry_kind"] == "text" and binding["cells"]["4"] == ["QID1", "9", "8"]
    survey = Survey.from_dict(r.survey.to_dict())
    item = survey["details"]
    column, = item.question_columns
    assert column["kind"] == "text" and column["required"]
    assert [field["key"] for field in column["fields"]] == ["7", "3"]
    skip, = [rule for rule in survey.rule_collection if rule.before_rule and rule.current_q == 1]
    assert skip.evaluate({"seen.answer": {"Pear": "Bought"}})
    assert not skip.evaluate({"seen.answer": {"Pear": "Tried"}})
    shown = item.render({"seen": {"answer": {"Pear": "Tried"}}})
    assert shown.question_items == ["row_4"]
    value = {"entry": {"7": "j@example.org", "3": "015"}}
    shown._validate_answer({"answer": {"row_4": value}})
    for wrong in ({"entry": {"7": "Joe"}}, {"entry": {"7": "Joe", "3": 15}}):
        with pytest.raises(QuestionAnswerValidationError):
            shown._validate_answer({"answer": {"row_4": wrong}})
    edited = item.render({"seen": {"answer": {"Apple": "Tried", "Pear": "Bought"}}})
    assert edited.question_items == ["row_2"]
    with pytest.raises(QuestionAnswerValidationError):
        edited._validate_answer({"answer": {"row_4": value}})


@pytest.mark.parametrize("fault", ["same_page", "constraint", "conditional_source", "duplicate"])
def test_text_grid_requires_a_known_submitted_source_and_plain_text(fault):
    data = text_grid()
    source, target, blocks, _ = data["SurveyElements"]
    elements = blocks["Payload"][0]["BlockElements"]
    if fault == "same_page":
        elements.pop(1)
    elif fault == "constraint":
        target["Payload"]["Validation"]["Settings"]["ContentType"] = "ValidEmail"
    elif fault == "conditional_source":
        source["Payload"]["Choices"]["9"]["DisplayLogic"] = condition(7)
    else:
        elements.insert(0, elements[0].copy())
    r = import_qsf(data)
    assert not any(x.get("cell_followup") for x in r.questions)
    assert any(x.source_id == "QID3" and x.feature == "DisplayLogic" for x in r.diagnostics)
