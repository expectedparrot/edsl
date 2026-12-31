"""An unplaced question cannot admit a branch of a randomizer."""

from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_constant_branches import displayed, gated, literal, run


def matrix_gate():
    test = dict(displayed("QID98"), ChoiceLocator="q://QID98/SelectedAnswerRecode/4",
                LeftOperand="q://QID98/ChoiceDisplayed/4")
    data = gated(test)
    elements = data["SurveyElements"]
    elements[-2]["Payload"].append({
        "ID": "BL_old", "Type": "Trash",
        "BlockElements": [{"Type": "Question", "QuestionID": "QID98"}],
    })
    elements.insert(0, {
        "Element": "SQ", "PrimaryAttribute": "QID98",
        "Payload": {
            "QuestionID": "QID98", "DataExportTag": "prior", "QuestionType": "Matrix",
            "Selector": "Likert", "SubSelector": "SingleAnswer", "QuestionText": "Review",
            "Choices": {"4": {"Display": "First"}}, "ChoiceOrder": [4],
            "Answers": {"1": {"Display": "Yes"}, "2": {"Display": "No"}}, "AnswerOrder": [1, 2],
        },
    })
    return data


def test_empty_pool_keeps_the_alternatives_without_reserving():
    data = matrix_gate()
    before = deepcopy(data)
    report = import_qsf(data, allocation_scope="study", include_archived_questions=True)
    assert data == before
    assert report.archived_questions.survey.question_names == ["prior"]
    assert len(report.inactive_branch_sources) == 3
    assert {d.source_id for d in report.diagnostics if d.feature == "InactiveAdmission"} == {
        "FL_gate_0", "FL_gate_1", "FL_gate_2"
    }
    plan, = report.assignments
    assert len(plan["alternatives"]) == 3
    row, = run(Survey.from_dict(report.survey.to_dict()), ["empty"])
    assert all(row.answer.get(name) is None for name in report.survey.question_names)


def test_mixed_pool_and_or_alternative_share_only_live_reservations():
    data = gated(displayed("QID99"))
    arms = data["SurveyElements"][-1]["Payload"]["Flow"][0]["Flow"]
    arms[1]["BranchLogic"]["0"]["1"] = dict(literal("True"), Conjunction="Or")
    arms[2] = arms[2]["Flow"][0]
    report = import_qsf(data, allocation_scope="study")
    assert {r["flow_id"] for r in report.inactive_branch_sources} == {"FL_gate_0", "FL_gate_1"}
    plan, = report.assignments
    rows = run(report.survey, ["a", "b", "c", "d"])
    assert sorted(r.answer[plan["question"]] for r in rows) == ["1", "1", "2", "2"]
    assert all(r.answer.get("a1") is None for r in rows)


@pytest.mark.parametrize("case", ["different_row", "hidden", "negative", "library", "unknown_row", "different_qid"])
def test_ambiguous_source_remains_under_review(case):
    data = matrix_gate()
    elements = data["SurveyElements"]
    arms = elements[-1]["Payload"]["Flow"][0]["Flow"]
    if case == "library":
        elements[-2]["Payload"][0]["ReferencedBlockID"] = "BL_external"
    if case == "unknown_row":
        elements[0]["Payload"]["Choices"] = {}
    for arm in arms:
        test = arm["BranchLogic"]["0"]["0"]
        if case == "different_row":
            test["LeftOperand"] = "q://QID98/ChoiceDisplayed/3"
        if case == "hidden":
            test["_HiddenExpression"] = True
        if case == "negative":
            test["Operator"] = "NotDisplayed"
        if case == "different_qid":
            test["QuestionIDFromLocator"] = "QID1"
    report = import_qsf(data, allocation_scope="study")
    assert not report.inactive_branch_sources
    assert any(d.feature == "Randomizer" for d in report.diagnostics)


def test_verified_external_display_is_per_respondent_and_precedes_allocation(tmp_path):
    import json

    from edsl import Agent, Model, Scenario, ScenarioList
    from tests.test_cli_qsf import invoke

    data = gated(displayed("QID99"))
    original = deepcopy(data)
    scope = {"allocation_scope": "study"}
    draft = import_qsf(data, **scope)
    fid, = draft.admission_displays
    record = draft.admission_displays[fid]
    assert record["external"] is None and record["question_id"] == "QID99"
    assert len(record["branch_ids"]) == len(draft.inactive_branch_sources) == 3
    decision = {fid: dict(record, external=True)}
    report = import_qsf(data, **scope, admission_displays=decision)
    assert report.admission_displays == decision and data == original
    assert not report.diagnostics and not report.inactive_branch_sources
    survey = Survey.from_dict(Survey.from_qsf(data, **scope, admission_displays=decision, strict=True).to_dict())
    plan, = report.assignments
    values = [None, False, "true", 1, True]
    rows = ScenarioList([Scenario({"index": i, record["scenario_field"]: v}) for i, v in enumerate(values)])
    results = survey.by(rows).by(Agent(traits={"respondent_id": "test"})).by(
        Model("test", canned_response="ok")
    ).run(cache=False, disable_remote_inference=True, disable_remote_cache=True, progress_bar=False,
          stop_on_exceptions=True)
    assert len(results) == len(values)
    for row in results:
        eligible = values[row.scenario["index"]] is True
        assert row.answer[plan["admission_display_check"]] == int(eligible)
        assert (row.answer.get(plan["question"]) is not None) == eligible
    missing, = run(survey, ["no_record"])
    assert missing.answer.get(plan["question"]) is None
    src, flags = tmp_path / "source.qsf", tmp_path / "flags.json"
    src.write_text(json.dumps(data))
    flags.write_text(json.dumps(decision))
    result, receipt = invoke(src, tmp_path / "study.ep", "--allocation-scope", "study",
                             "--admission-displays", str(flags))
    assert result.exit_code == 0, result.output
    assert receipt["data"]["admission_displays"] == decision
    assert json.loads((tmp_path / "study.ep.qsf-report.json").read_text())["admission_displays"] == decision


@pytest.mark.parametrize("case", ["unconfirmed", "false", "numeric", "column", "stale", "extra",
                                   "scope", "duplicate", "different", "or", "negative", "library", "placed"])
def test_no_blanket_admission_or_partial_binding(case):
    data = gated(displayed("QID99"))
    draft = import_qsf(data, allocation_scope="study")
    fid, = draft.admission_displays
    record = dict(draft.admission_displays[fid], external=True)
    decision = {fid: record}
    elements = data["SurveyElements"]
    arms = elements[-1]["Payload"]["Flow"][0]["Flow"]
    if case in ("unconfirmed", "false", "numeric"):
        record["external"] = {"unconfirmed": None, "false": False, "numeric": 1}[case]
    elif case == "column":
        record["scenario_field"] = "other"
    elif case == "stale":
        elements[0]["Payload"]["QuestionText"] = "Changed"
    elif case == "extra":
        decision["unknown"] = record
    elif case == "duplicate":
        arms[1]["FlowID"] = arms[0]["FlowID"]
    elif case == "different":
        arms[0]["BranchLogic"]["0"]["0"] = displayed("QID100")
    elif case == "or":
        arms[0]["BranchLogic"]["0"]["1"] = dict(literal(True), Conjuction="Or")
    elif case == "negative":
        arms[0]["BranchLogic"]["0"]["0"] = displayed("QID99", "NotDisplayed")
    elif case == "library":
        elements[-2]["Payload"][0]["ReferencedBlockID"] = "BL_missing"
    elif case == "placed":
        elements[-2]["Payload"][0]["BlockElements"].append(dict(Type="Question", QuestionID="QID99"))
    if case in {"duplicate", "different", "or", "negative", "library", "placed"}:
        assert not import_qsf(data, allocation_scope="study").admission_displays
    with pytest.raises(ValueError, match="admission_displays"):
        import_qsf(data, allocation_scope=None if case == "scope" else "study", admission_displays=decision)
