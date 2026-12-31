"""The parent and nested column give the same points under different IDs."""

from copy import deepcopy
import json

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_side_by_side import table
from tests.surveys.test_qsf_stratified_allocation import branch


def graded(nested=False):
    data, raw, column = table()
    raw["Randomization"] = {"Type": "All", "Advanced": None, "TotalRandSubset": ""}
    column["GradingData"] = [
        dict(ChoiceID=row, AnswerID=option, Grades={"SC_a": score, "SC_b": str(2 * score)})
        for row, option, score in [(3, "7", -2), (6, "7", 3), (6, "1", 2)]
    ]
    raw["GradingData"] = [
        dict(ChoiceID=str(c["ChoiceID"]), AnswerID="4", SeriesID=c["AnswerID"],
             Grades={k: str(v) for k, v in c["Grades"].items()})
        for c in reversed(column["GradingData"])
    ]
    elements = data["SurveyElements"]
    block = elements[-2]["Payload"][0]
    del block["BlockElements"][0]["SkipLogic"]
    flow = elements[-1]["Payload"]["Flow"]
    save = dict(Type="EmbeddedData", FlowID="FL_save", EmbeddedData=[
        dict(Type="Custom", Field="points", Value="${gr://SC_a/Score}"),
        dict(Type="Custom", Field="double", Value="${gr://SC_b/Score}"),
    ])
    if nested:
        elements.insert(0, dict(Element="SQ", PrimaryAttribute="QID3", Payload=dict(
            QuestionID="QID3", QuestionText="Describe it", QuestionType="TE", Selector="SL",
            DataExportTag="description",
        )))
        elements[-2]["Payload"].append(dict(
            ID="BL_nested", Description="Shown together",
            BlockElements=[block["BlockElements"].pop(), dict(Type="Question", QuestionID="QID3")],
        ))
        block["BlockElements"].pop()
        save["EmbeddedData"].append(dict(Type="Custom", Field="notes", Value="${q://QID3/ChoiceTextEntryValue}"))
        flow.append(branch("QID1", 7, [
            dict(ID="BL_nested", Type="Standard", FlowID="FL_table"),
            branch("QID1", 7, [save], "FL_copy"),
        ], "FL_branch"))
    else:
        flow.append(save)
    return data, raw, column, save


def test_scored_column_uses_option_ids_not_recodes(tmp_path):
    data, _, _, _ = graded()
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey["feedback"].randomize_items
    assert report.side_by_side["feedback"]["score_categories"] == ["SC_a", "SC_b"]
    fields = report.assignments[0]["fields"]
    for cells, expected in [
        ({"First": "Never", "Second": "Never"}, 1),
        ({"First": "Always", "Second": "Always"}, 2),
        ({"First": "Never"}, -2), ({}, 0), (None, 0),
    ]:
        context = {"feedback": {"answer": cells}}
        for key, factor in [("points", 1), ("double", 2)]:
            assert survey[fields[key]].answer_question_directly(context)["answer"] == factor * expected
    path = tmp_path / "table.qsf"
    path.write_text(json.dumps(data))
    result = CliRunner().invoke(app, ["surveys", "import-qsf", str(path), "-o", str(tmp_path / "table.ep")])
    assert result.exit_code == 0, result.output
    row, = json.loads(result.output)["data"]["graded_tables"]
    assert row["column_qid"] == "QID2#4" and row["score_categories"] == ["SC_a", "SC_b"]


def test_nested_scores_forward_guarded_entry_verbatim():
    data, _, _, _ = graded(nested=True)
    report = import_qsf(data)
    plan, = [a for a in report.assignments if a["kind"] == "conditional_calculated_write"]
    assert plan["answer_inputs"] == {"QID3": "description"}
    text = "0003 {{ 2 + 3 }}"
    context = {"feedback": {"answer": {"Second": "Never"}}, "description": {"answer": text}}
    for taken in (False, True):
        if taken:
            context[plan["condition_question"]] = {"answer": "taken"}
        for key, value in [("points", "3"), ("double", "6"), ("notes", text)]:
            item = report.survey[plan["fields"][key]]
            assert item.answer_question_directly(context)["answer"] == (value if taken else "")


@pytest.mark.parametrize("problem", ["missing", "duplicate", "conflict", "column", "option", "row", "decimal"])
def test_unproven_grade_tables_are_never_counted(problem):
    data, parent, column, _ = graded()
    cell = parent["GradingData"][0]
    if problem == "missing":
        column.pop("GradingData")
    elif problem == "duplicate":
        parent["GradingData"].append(cell)
    elif problem == "conflict":
        cell["Grades"]["SC_b"] = "4" if cell["Grades"]["SC_b"] != "4" else "6"
    elif problem == "column":
        cell["AnswerID"] = "1"
    elif problem == "option":
        cell["SeriesID"] = "99"
    elif problem == "row":
        cell["ChoiceID"] = 99
    else:
        cell["Grades"]["SC_a"] = "2.2"
    report = import_qsf(data)
    assert "feedback" not in report.survey.question_names
    assert not any(a["kind"] == "score_field_write" for a in report.assignments)


def test_independent_answer_export_keeps_labels_and_flags_unresolved_date():
    data, _, _, save = graded()
    save["EmbeddedData"].extend([
        dict(Type="Custom", Field="Selected label", Value="${q://QID1/ChoiceGroup/SelectedChoices}"),
        dict(Type="Custom", Field="Date", Value="${date://CurrentDate/PT}"),
    ])
    report = import_qsf(data)
    score, copy = report.assignments
    assert score["export_fields"] == copy["fields"]
    assert score["unresolved_fields"] == ["Date"]
    assert any(d.source_id == "FL_save" and "Date" in d.message for d in report.diagnostics)
    item = report.survey[copy["fields"]["Selected label"]]
    assert item.answer_question_directly({"consent": {"answer": "Oui"}})["answer"] == "Oui"
    save["EmbeddedData"].append(dict(Type="Custom", Field="stale", Value="${e://Field/points}"))
    assert not import_qsf(data).assignments
