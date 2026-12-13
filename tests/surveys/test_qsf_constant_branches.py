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
