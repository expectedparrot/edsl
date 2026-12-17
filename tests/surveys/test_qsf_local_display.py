"""Keep local display dependencies tied to a visible controller on the current visit."""

from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_constant_branches import displayed
from tests.surveys.test_qsf_entry_conditions import source
from tests.surveys.test_qsf_native_randomization import instrument
from tests.surveys.test_qsf_stratified_allocation import branch


def select(name):
    return branch("QID" + name, "2", [], "unused")["BranchLogic"]


def conditional_chain(kind="text", operator="Displayed"):
    doc = instrument([("pick", "entry", "asked", "last"), ("finish",)])
    elements = doc["SurveyElements"]
    for i in (0, 2):
        elements[i]["Payload"].update(
            QuestionType="MC", Selector="SAVR", ChoiceOrder=["1", "2"],
            Choices={"1": {"Display": "Skip"}, "2": {"Display": "Read"}},
        )
    entry = elements[1]["Payload"]
    entry["DisplayLogic"] = select("pick")
    test = displayed("QIDentry", operator)
    if kind == "message":
        entry.update(QuestionType="DB", Selector="TB")
    else:
        test.update(
            ChoiceLocator="q://QIDentry/ChoiceTextEntryValue",
            LeftOperand="q://QIDentry/ChoiceDisplayed",
        )
        if kind == "number":
            entry["Validation"] = source("EqualTo", "1", numeric=True)["SurveyElements"][0]["Payload"]["Validation"]
    elements[2]["Payload"]["DisplayLogic"] = {
        "Type": "BooleanExpression", "0": {"Type": "If", "0": test}
    }
    elements[3]["Payload"]["DisplayLogic"] = select("asked")
    return doc


def saved(doc):
    report = import_qsf(doc)
    assert not [d for d in report.diagnostics if d.feature in ("DisplayLogic", "SkipLogic")]
    return Survey.from_dict(report.survey.to_dict())


@pytest.mark.parametrize("kind", ["text", "number", "message"])
@pytest.mark.parametrize("op", ["Displayed", "NotDisplayed"])
def test_blank_visible_entry_and_stale_hidden_answer(kind, op):
    survey = saved(conditional_chain(kind, op))
    for pick in ("Skip", "Read"):
        show = (pick == "Read") == (op == "Displayed")
        for entry in (None, "old" if kind == "text" else 3):
            answers = dict(pick=pick, entry=entry, asked="Read")
            assert survey.next_question("entry", answers).question_name == ("asked" if show else "finish")
            assert survey.next_question("asked", answers).question_name == ("last" if show else "finish")


def test_landing_on_a_followup_can_bypass_the_message():
    doc = conditional_chain("message")
    sequence = doc["SurveyElements"][-2]["Payload"][0]["BlockElements"]
    sequence[0]["SkipLogic"] = [
        dict(SkipLogicID=1, Condition="Selected", ChoiceLocator="q://QIDpick/SelectableChoice/1",
             SkipToDestination="QIDasked")
    ]
    assert any(d.feature == "DisplayLogic" and d.source_id == "QIDasked"
               for d in import_qsf(doc).diagnostics)
    sequence[0]["SkipLogic"][0]["SkipToDestination"] = "QIDlast"
    report = import_qsf(doc)
    assert not any(d.feature == "DisplayLogic" and d.source_id == "QIDasked" for d in report.diagnostics)


@pytest.mark.parametrize("invalid", [
    dict(_HiddenExpression=True), dict(QuestionIsInLoop="yes"),
    dict(QuestionIDFromLocator="QIDpick"), dict(LeftOperand="q://QIDentry/ChoiceDisplayed/1"),
    dict(RightOperand="something"),
])
def test_a_mismatched_entry_locator_stays_unresolved(invalid):
    doc = conditional_chain()
    doc["SurveyElements"][2]["Payload"]["DisplayLogic"]["0"]["0"].update(invalid)
    assert any(d.feature == "DisplayLogic" and d.source_id == "QIDasked"
               for d in import_qsf(doc).diagnostics)


def test_empty_entry_submits_before_showing_a_followup():
    doc = instrument([("entry", "matched"), ("everyone",)])
    logic = source("Empty", None)["SurveyElements"][-1]["Payload"]["Flow"][1]["BranchLogic"]
    doc["SurveyElements"][1]["Payload"]["DisplayLogic"] = logic
    survey = saved(doc)
    first = survey.next_group()
    assert first["question_names"] == ["entry"]
    for answer in ("", None, " ", "0"):
        page = survey.next_group(first["group_name"], {"entry": answer})
        assert page["question_names"] == (["everyone"] if answer else ["matched"])


def test_repeated_block_compares_its_own_submitted_number():
    doc = instrument([("entry", "matched"), ("everyone",)])
    elements = doc["SurveyElements"]
    template = source("GreaterThan", "1", numeric=True)["SurveyElements"]
    elements[0]["Payload"]["Validation"] = template[0]["Payload"]["Validation"]
    elements[1]["Payload"]["DisplayLogic"] = template[-1]["Payload"]["Flow"][1]["BranchLogic"]
    elements[-2]["Payload"][0]["BlockElements"].insert(1, {"Type": "Page Break"})
    flow = elements[-1]["Payload"]["Flow"]
    flow.insert(1, dict(deepcopy(flow[0]), FlowID="FL_again"))
    survey = saved(doc)
    for first, second in [(1, 2), (2, 1)]:
        answers = dict(entry=first, entry_2=second)
        assert survey.next_question("entry", answers).question_name == ("matched" if first > 1 else "entry_2")
        assert survey.next_question("entry_2", answers).question_name == ("matched_2" if second > 1 else "everyone")
