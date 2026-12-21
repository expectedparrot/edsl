"""Broken screening references need evidence and an inspectable decision."""

from copy import deepcopy
import json

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_constant_branches import _inactive_gate
from tests.surveys.test_qsf_entry_quotas import source as entry_source
from tests.surveys.test_qsf_stratified_allocation import run


def radio():
    data, group = _inactive_gate()
    q = data["SurveyElements"][1]["Payload"]
    q.update(
        QuestionDescription="Choose one",
        QuestionText="Choose one",
        Choices={"3": {"Display": "Yes"}, "4": {"Display": "No"}},
        ChoiceOrder=["3", "4"],
        RecodeValues={"3": "3", "4": "4"},
        Validation={"Settings": {"ForceResponse": "ON"}},
    )
    test = group["0"]
    path = "q://QID1/SelectableChoice/1"
    test.update(
        QuestionID="QID1",
        QuestionIDFromLocator="QID1",
        Operator="NotSelected",
        LeftOperand=path,
        ChoiceLocator=path,
        Description='<span class="ConjDesc">If</span> <span class="QuestionDesc">Choose\none</span> '
        '<span class="LeftOpDesc">Yes</span> Is <span class="OpDesc">Not Selected</span>',
    )
    return data, test, q


def test_recovered_screen_in_saved_survey_and_cli(tmp_path):
    data, _, _ = radio()
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    assert [
        d.feature
        for d in report.diagnostics
        if d.feature not in ("Validation", "EmbeddedData", "StimulusContext")
    ] == ["RecoveredSelection"]
    survey = Survey.from_dict(report.survey.to_dict())
    for answer, expected in [("Yes", "feedback"), ("No", report.flow_endings[0]["question"])]:
        session = survey.start_session()
        session.answer("consent", answer)
        session.forward()
        assert session.current_name == expected
    path = tmp_path / "screen.qsf"
    path.write_text(json.dumps(data))
    result = CliRunner().invoke(
        app, ["surveys", "import-qsf", str(path), "--output", str(tmp_path / "sample.ep")]
    )
    payload = json.loads(result.stdout)
    assert payload["status"] == "ok", payload
    assert payload["data"]["requires_review"]
    assert payload["data"]["renumbered_radios"] == [
        dict(
            kind="renumbered_radio",
            flow_id="FL_gate",
            qid="QID1",
            choice_id="1",
            resolved_choice_id="3",
        )
    ]


@pytest.mark.parametrize(
    "case", ["label", "duplicate", "order", "description", "optional", "recodes", "script"]
)
def test_ambiguous_repair_is_rejected(case):
    data, test, q = radio()
    if case == "label":
        test["Description"] = test["Description"].replace("Yes", "No")
    elif case == "duplicate":
        q["Choices"]["4"]["Display"] = "Yes"
    elif case == "order":
        q["ChoiceOrder"].reverse()
    elif case == "description":
        q["QuestionDescription"] = "Another"
    elif case == "optional":
        q.pop("Validation")
    elif case == "recodes":
        q["RecodeValues"]["3"] = "1"
    else:
        q["QuestionJS"] = "custom()"
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
    assert not any(a["kind"] == "renumbered_radio" for a in report.assignments)


def numeric_test(test):
    path = "q://QID99/ChoiceNumericEntryValue/1"
    test.update(ChoiceLocator=path, LeftOperand=path, Operator="EqualTo", RightOperand="5")


@pytest.mark.parametrize("kind", ["missing_entry", "missing_numeric_entry", "deleted_radio"])
def test_impossible_term_preserves_live_or_sibling(kind):
    data, group = _inactive_gate()
    elements = data["SurveyElements"]
    group["1"] = dict(
        group["0"],
        QuestionID="QID1",
        QuestionIDFromLocator="QID1",
        ChoiceLocator="q://QID1/SelectableChoice/3",
        LeftOperand="q://QID1/SelectableChoice/3",
        Conjunction="Or",
    )
    if kind == "deleted_radio":
        deleted = deepcopy(elements[1])
        deleted["PrimaryAttribute"] = deleted["Payload"]["QuestionID"] = "QID99"
        elements.append(deleted)
        elements[2]["Payload"].append(
            {
                "Type": "Trash",
                "ID": "BL_trash",
                "BlockElements": [{"Type": "Question", "QuestionID": "QID99"}],
            }
        )
        group["0"]["Operator"] = "NotSelected"
    elif kind == "missing_numeric_entry":
        numeric_test(group["0"])
    else:
        group["0"] = dict(
            Type="Expression",
            LogicType="EmbeddedField",
            Operator="Contains",
            LeftOperand="exclude",
            RightOperand="${q://QID99/ChoiceTextEntryValue}",
        )
    report = import_qsf(data)
    assert [
        d.feature
        for d in report.diagnostics
        if d.feature not in ("Validation", "EmbeddedData", "StimulusContext")
    ] == ["InactiveSelection"]
    (proof,) = report.inactive_branch_sources
    assert proof["reason"] == kind
    assert proof["operator"] == group["0"]["Operator"]
    assert proof["definition_present"] is (kind == "deleted_radio")
    restored = Survey.from_dict(report.survey.to_dict())
    for answer, expected in [("Oui", "feedback"), ("Non", report.flow_endings[0]["question"])]:
        session = restored.start_session()
        if kind == "missing_entry":
            assert session.current().question_type == "compute"
            session.answer(session.current_name, "codes")
            session.forward()
        session.answer("consent", answer)
        session.forward()
        assert session.current_name == expected
    elements[3]["Payload"]["Flow"].append({"Type": "ReferenceSurvey", "FlowID": "FL_more"})
    draft = import_qsf(data)
    assert not draft.inactive_branch_sources
    assert any(d.feature == "BranchLogic" for d in draft.diagnostics)


@pytest.mark.parametrize(
    "change",
    [
        {"RightOperand": "0"},
        {"RightOperand": "${e://Field/Coin}"},
        {"Operator": "NotEqualTo"},
        {"Operator": "GreaterThanOrEqual"},
        {"QuestionIDFromLocator": "QID1"},
        {"ChoiceLocator": "q://QID1/ChoiceNumericEntryValue/1"},
        {"LeftOperand": "q://QID99/ChoiceNumericEntryValue/2"},
        {"QuestionIsInLoop": "yes"},
        {"_HiddenExpression": True},
        {"Extension": "unknown"},
    ],
)
def test_missing_numeric_answer_leaves_uncertain_comparisons_unresolved(change):
    data, group = _inactive_gate()
    numeric_test(group["0"])
    group["0"].update(change)
    report = import_qsf(data)
    assert not report.inactive_branch_sources
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_numeric_definition_in_trash_is_not_proof_of_a_missing_question():
    data, group = _inactive_gate()
    numeric_test(group["0"])
    elements = data["SurveyElements"]
    deleted = deepcopy(elements[1])
    deleted["PrimaryAttribute"] = deleted["Payload"]["QuestionID"] = "QID99"
    elements.append(deleted)
    elements[2]["Payload"].append(
        {
            "Type": "Trash",
            "ID": "BL_trash",
            "BlockElements": [{"Type": "Question", "QuestionID": "QID99"}],
        }
    )
    report = import_qsf(data)
    assert not report.inactive_branch_sources
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


@pytest.mark.parametrize("limit", [0, 1])
def test_display_only_quota_still_checks_entry(limit):
    data = entry_source(limit)
    elements = data["SurveyElements"]
    first = elements[0]
    first["PrimaryAttribute"] = "QID1"
    first["Payload"] = dict(
        QuestionID="QID1",
        QuestionText="Welcome",
        DataExportTag="welcome",
        QuestionType="DB",
        Selector="TB",
        ChoiceOrder=[],
    )
    blocks = next(e["Payload"] for e in elements if e["Element"] == "BL")
    blocks[0]["BlockElements"][0]["QuestionID"] = "QID1"
    test = elements[-1]["Payload"]["Logic"]["0"]["0"]
    path = "q://QID1/SelectableChoice/1"
    test.update(
        QuestionID="QID1", QuestionIDFromLocator="QID1", ChoiceLocator=path, LeftOperand=path
    )
    report = import_qsf(data, allocation_scope=f"welcome-{limit}")
    (plan,) = report.quotas
    assert plan["display_only_selections"] == ["QID1"]
    assert plan["condition"] == "False"
    assert [
        d.feature
        for d in report.diagnostics
        if d.feature not in ("Validation", "EmbeddedData", "StimulusContext")
    ] == ["InactiveSelection"]
    for rid in ("first", "second"):
        answers = run(report.survey, [(rid, "", "")])[0].answer
        assert answers[plan["checks"][0]["question"]] == ("open" if limit else "met")
        assert not answers.get(plan["question"])
        assert bool(answers.get("end")) == bool(limit)
