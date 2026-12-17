"""Restore one archived radio question only after reviewing its exact placement."""

from copy import deepcopy
import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import instrument
from tests.test_cli_qsf import invoke


def screen():
    data = instrument()
    items = data["SurveyElements"]
    blocks = items[2]["Payload"]
    flow = items[3]["Payload"]["Flow"]
    blocks[0].update(Type="Standard", BlockElements=[dict(Type="Question", QuestionID="QID1")])
    blocks.extend([
        dict(ID="BL_end", Type="Standard", BlockElements=[dict(Type="Question", QuestionID="QID2")]),
        dict(ID="BL_trash", Type="Trash", BlockElements=[dict(Type="Question", QuestionID="QID3")]),
    ])
    items.append(dict(Element="SQ", PrimaryAttribute="QID3", Payload=dict(
        items[1]["Payload"], QuestionID="QID3", DataExportTag="screen", QuestionText="Eligible?"
    )))
    first = dict(Type="Expression", LogicType="Question", Operator="NotSelected", QuestionID="QID1",
                 LeftOperand="q://QID1/SelectableChoice/7", ChoiceLocator="q://QID1/SelectableChoice/7")
    last = dict(Type="Expression", LogicType="Question", QuestionID="QID3", QuestionIDFromLocator="QID3",
                LeftOperand="q://QID3/SelectableChoice/7", Description="Invalid Logic", Conjuction="Or")
    flow.extend([
        dict(Type="Branch", FlowID="FL_check", Flow=[dict(Type="EndSurvey", FlowID="FL_exit")],
             BranchLogic={"Type": "BooleanExpression", "0": {"0": first, "1": last, "Type": "If"}}),
        dict(Type="Standard", ID="BL_end", FlowID="FL_end"),
    ])
    return data


@pytest.mark.parametrize("operator", ["Selected", "NotSelected"])
def test_reviewed_screen_cli_and_original_source(tmp_path, operator):
    data = screen()
    original = deepcopy(data)
    draft = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in draft.diagnostics)
    assert "screen" not in draft.survey.question_names
    record = draft.restored_screens["FL_check"]
    assert record["operator"] is None and record["after_qid"] == "QID1"
    binding = {"FL_check": dict(record, operator=operator)}
    report = import_qsf(data, restored_screens=binding, include_archived_questions=True)
    assert not report.diagnostics
    assert report.source == draft.source and data == original
    assert report.restored_screens == binding
    assert not any(r["qid"] == "QID3" for r in report.archived_questions.questions)
    survey = Survey.from_qsf(data, restored_screens=binding, strict=True)
    assert survey.question_names == ["consent", "screen", "qsf_end_survey", "feedback"]
    rule, = [r for r in survey.rule_collection.non_default_rules if r.before_rule and r.current_q == 2]
    for first in ("Oui", "Non"):
        for last in ("Oui", "Non"):
            skip = rule.evaluate({"consent.answer": first, "screen.answer": last})
            assert skip == (first == "Oui" and ((last == "Oui") != (operator == "Selected")))
    src, decisions = tmp_path / "source.qsf", tmp_path / "screen.json"
    src.write_text(json.dumps(data))
    decisions.write_text(json.dumps(binding))
    result, receipt = invoke(src, tmp_path / "screen.ep", "--restored-screens", str(decisions))
    assert result.exit_code == 0, result.output
    assert receipt["data"]["restored_screens"] == binding
    assert json.loads((tmp_path / "screen.ep.qsf-report.json").read_text())["restored_screens"] == binding


@pytest.mark.parametrize("case", ["missing", "unknown", "stale", "choice", "block", "extra", "unconfirmed"])
def test_no_stale_or_ambiguous_decisions(case):
    data = screen()
    record = dict(import_qsf(data).restored_screens["FL_check"], operator="NotSelected")
    decisions = {"FL_check": record}
    if case == "missing":
        decisions.clear()
    elif case == "extra":
        decisions["FL_other"] = record
    elif case == "stale":
        data["SurveyElements"][4]["Payload"]["Choices"]["7"]["Display"] = "Other"
    elif case == "choice":
        record["choice_id"] = "3"
    elif case == "block":
        record["block_id"] = "BL_end"
    else:
        record["operator"] = None if case == "unconfirmed" else "EqualTo"
    with pytest.raises(ValueError, match="restored_screens"):
        import_qsf(data, restored_screens=decisions)


@pytest.mark.parametrize("case", ["reused", "active", "logic", "random", "and", "script", "skip", "ambiguous", "duplicate"])
def test_no_candidate_when_placement_or_predicate_is_ambiguous(case):
    data = screen()
    items = data["SurveyElements"]
    blocks, flow = items[2]["Payload"], items[3]["Payload"]["Flow"]
    term = flow[1]["BranchLogic"]["0"]["1"]
    if case == "reused":
        flow.append(dict(flow[0], FlowID="FL_again"))
    elif case == "active":
        blocks[-1]["Type"] = "Standard"
    elif case == "logic":
        term["Operator"] = "Selected"
    elif case == "and":
        term["Conjuction"] = "And"
    elif case == "ambiguous":
        term["Conjunction"] = "And"
    elif case == "duplicate":
        flow[1]["Flow"][0]["FlowID"] = "FL_end"
    elif case == "random":
        blocks[0]["Options"] = dict(RandomizeQuestions="true")
    elif case == "skip":
        blocks[-1]["BlockElements"][0]["SkipLogic"] = []
    else:
        items[4]["Payload"]["QuestionJS"] = "custom"
    assert not import_qsf(data).restored_screens
