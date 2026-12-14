from collections import Counter
from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_balanced_allocation import balanced_source, run


def literal(value):
    return {"Type": "Expression", "LogicType": "BooleanValue", "Value": value}


def displayed(qid, operator="Displayed"):
    return {
        "Type": "Expression",
        "LogicType": "Question",
        "QuestionID": qid,
        "ChoiceLocator": f"q://{qid}/DisplayableQuestion/1",
        "LeftOperand": f"q://{qid}/QuestionDisplayed",
        "QuestionIDFromLocator": qid,
        "QuestionIsInLoop": "no",
        "Operator": operator,
    }


def gated(*tests):
    data = balanced_source()
    draw = data["SurveyElements"][-1]["Payload"]["Flow"][0]
    for i, block in enumerate(draw["Flow"]):
        draw["Flow"][i] = {
            "Type": "Branch",
            "FlowID": f"FL_gate_{i}",
            "BranchLogic": {
                "Type": "BooleanExpression",
                "0": {
                    "Type": "If",
                    **{str(j): deepcopy(t) for j, t in enumerate(tests)},
                },
            },
            "Flow": [block],
        }
    return data


@pytest.mark.parametrize(
    "tests",
    [
        [literal("True")],
        [displayed("QIDb1"), dict(displayed("QIDb1", "NotDisplayed"), Conjuction="Or")],
    ],
)
def test_always_eligible_draw_uses_shared_allocation(tmp_path, tests):
    data = gated(*tests)
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="study")
    assert data == original
    assert not report.diagnostics
    (draw,) = report.assignments
    assert draw["kind"] == "balanced_allocation"
    path = tmp_path / "branch.ep"
    report.survey.save(str(path))
    results = run(Survey.load(str(path)), [f"user-{i}" for i in range(6)])
    assert Counter(r.answer[draw["question"]] for r in results) == {
        "0": 2,
        "1": 2,
        "2": 2,
    }
    for result in results:
        for arm in draw["alternatives"]:
            shown = arm["alternative"] == result.answer[draw["question"]]
            for name in arm["questions"]:
                assert result.answer.get(name) == ("ok" if shown else None)


@pytest.mark.parametrize(
    "tests",
    [
        [literal(False)],
        [
            displayed("QIDb1"),
            dict(displayed("QIDb1", "NotDisplayed"), Conjunction="And"),
        ],
    ],
)
def test_never_eligible_draw_does_not_allocate(tests):
    report = import_qsf(gated(*tests), allocation_scope="study")
    assert not report.diagnostics
    (row,) = run(report.survey, ["skipped"])
    assert all(row.answer.get(name) is None for name in report.survey.question_names)


@pytest.mark.parametrize(
    "tests",
    [
        [literal(1)],
        [literal("true")],
        [dict(literal("True"), Operator="IsNot")],
        [displayed("QIDb1")],
        [
            displayed("QIDb1"),
            dict(displayed("QIDa1", "NotDisplayed"), Conjunction="Or"),
        ],
        [
            displayed("QIDmissing"),
            dict(displayed("QIDmissing", "NotDisplayed"), Conjunction="Or"),
        ],
        [
            displayed("QIDb1"),
            dict(
                displayed("QIDb1", "NotDisplayed"),
                QuestionIsInLoop="yes",
                Conjunction="Or",
            ),
        ],
        [
            displayed("QIDb1"),
            dict(
                displayed("QIDb1", "NotDisplayed"), Conjunction="Or", Conjuction="And"
            ),
        ],
        [
            displayed("QIDb1"),
            dict(displayed("QIDb1", "NotDisplayed"), Conjunction="Or"),
            dict(literal("False"), Conjunction="And"),
        ],
    ],
)
def test_unresolved_condition_cannot_enable_balanced_draw(tests):
    report = import_qsf(gated(*tests), allocation_scope="study")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not report.assignments


def _inactive_gate():
    from tests.surveys.test_qsf_import import instrument

    data = instrument()
    elements = data["SurveyElements"]
    block = elements[2]["Payload"][0]
    block["BlockElements"] = [{"Type": "Question", "QuestionID": "QID1"}]
    elements[2]["Payload"].append({
        "ID": "BL_next", "BlockElements": [{"Type": "Question", "QuestionID": "QID2"}],
    })
    test = dict(
        displayed("QID99", "Selected"),
        ChoiceLocator="q://QID99/SelectableChoice/3",
        LeftOperand="q://QID99/SelectableChoice/3",
    )
    group = {"Type": "If", "0": test}
    elements[3]["Payload"]["Flow"].extend([
        {
            "Type": "Branch", "FlowID": "FL_gate",
            "BranchLogic": {"Type": "BooleanExpression", "0": group},
            "Flow": [{"Type": "EndSurvey", "FlowID": "FL_end"}],
        },
        {"Type": "Standard", "ID": "BL_next", "FlowID": "FL_next"},
    ])
    return data, group


@pytest.mark.parametrize("archived", [False, True])
@pytest.mark.parametrize("operator", ["Displayed", "Selected"])
def test_positive_test_without_a_live_source_keeps_the_exit_guarded(archived, operator):
    data, group = _inactive_gate()
    if operator == "Displayed":
        group["0"] = displayed("QID99")
    if archived:
        elements = data["SurveyElements"]
        elements[2]["Payload"].append({
            "Type": "Trash", "ID": "BL_trash",
            "BlockElements": [{"Type": "Question", "QuestionID": "QID99"}],
        })
        deleted = deepcopy(elements[1])
        deleted["PrimaryAttribute"] = deleted["Payload"]["QuestionID"] = "QID99"
        elements.append(deleted)
    original = deepcopy(data)
    report = import_qsf(data, include_archived_questions=True)
    assert data == original
    assert report.inactive_branch_sources == [
        dict(flow_id="FL_gate", qid="QID99", operator=operator, definition_present=archived)
    ]
    assert report.flow_endings[0]["flow_id"] == "FL_end"
    assert not report.diagnostics
    for answer in ("Oui", "Non"):
        session = Survey.from_dict(report.survey.to_dict()).start_session()
        session.answer("consent", answer)
        session.forward()
        assert session.current_name == "feedback"


def test_inactive_choice_does_not_mask_the_other_side_of_or():
    data, group = _inactive_gate()
    group["1"] = dict(
        group["0"], QuestionID="QID1", QuestionIDFromLocator="QID1",
        ChoiceLocator="q://QID1/SelectableChoice/3", LeftOperand="q://QID1/SelectableChoice/3",
        Conjunction="Or",
    )
    report = import_qsf(data)
    assert not report.diagnostics
    for answer, expected in [("Oui", "feedback"), ("Non", None)]:
        session = report.survey.start_session()
        session.answer("consent", answer)
        session.forward()
        if expected is None:
            marker = report.flow_endings[0]["question"]
            assert session.current_name == marker
            session.answer(marker, "end")
            session.forward()
        assert session.current_name == expected


@pytest.mark.parametrize("case", [
    "negative", "locator", "later", "missing_block", "external", "reference",
    "loop", "script", "unsupported_sibling", "missing_definition",
])
def test_incomplete_inventory_or_ambiguous_reference_stays_under_review(case):
    data, group = _inactive_gate()
    elements = data["SurveyElements"]
    flow = elements[3]["Payload"]["Flow"]
    if case == "negative":
        group["0"]["Operator"] = "NotSelected"
    elif case == "locator":
        group["0"]["ChoiceLocator"] = "q://QID1/SelectableChoice/3"
    elif case == "later":
        elements[0]["PrimaryAttribute"] = elements[0]["Payload"]["QuestionID"] = "QID99"
        elements[2]["Payload"][1]["BlockElements"][0]["QuestionID"] = "QID99"
    elif case == "missing_definition":
        elements[2]["Payload"][1]["BlockElements"].append({"Type": "Question", "QuestionID": "QID99"})
    elif case == "missing_block":
        flow.append({"Type": "Block", "ID": "BL_absent", "FlowID": "FL_missing"})
    elif case == "reference":
        elements[2]["Payload"][0]["ReferencedBlockID"] = "BL_other"
    elif case == "external":
        flow.append({"Type": "ReferenceSurvey", "FlowID": "FL_more"})
    elif case == "loop":
        group["0"]["QuestionIsInLoop"] = "yes"
    elif case == "script":
        elements[1]["Payload"]["QuestionJS"] = "custom()"
    else:
        group["1"] = dict(group["0"], Operator="NotSelected", Conjunction="Or")
    report = import_qsf(data)
    assert not report.inactive_branch_sources
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
