"""Allocation happens on entry to each shuffled round, without replacement."""

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_balanced_allocation import run
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_piped_writes import write


def source():
    topics = ("music", "sports", "travel")
    data = instrument(
        [[f"q_{i}_{topic}"] for i in range(3) for topic in topics] + [["finish"]]
    )
    data["SurveyElements"][9]["Payload"]["QuestionText"] = "Seen ${e://Field/music}"
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    groups = []
    for i in range(3):
        arms = []
        for j, key in enumerate(topics):
            gate = dict(
                Type="Expression",
                LogicType="EmbeddedField",
                Operator="EqualTo",
                LeftOperand=key,
                RightOperand="False",
            )
            arms.append(
                dict(
                    Type="Branch",
                    FlowID=f"FL_arm_{i}_{j}",
                    BranchLogic={
                        "Type": "BooleanExpression",
                        "0": {"Type": "If", "0": gate},
                    },
                    Flow=[flow[i * 3 + j], write(f"{i}_{j}", **{key: "True"})],
                )
            )
        draw = randomizer(
            arms[i:] + arms[:i], name=f"FL_draw_{i}", SubSet=1, EvenPresentation=i != 1
        )
        groups.append(dict(Type="Group", FlowID=f"FL_group_{i}", Flow=[draw]))
    flow[:] = [
        write("start", **dict.fromkeys(topics, "False")),
        randomizer(groups),
        flow[-1],
    ]
    return data, flow


def test_serialized_rounds_ask_distinct_topics(tmp_path):
    data, _ = source()
    report = import_qsf(data, allocation_scope=str(tmp_path))
    assert not report.diagnostics
    rounds = [a for a in report.assignments if a["kind"] == "distinct_round"]
    assert len(rounds) == 3 and len({a["state_id"] for a in rounds}) == 1
    survey = Survey.from_dict(report.survey.to_dict())
    assert len(survey.question_order["block_order"]) == 1
    results = run(survey, [f"id{i}" for i in range(6)])
    for result in results:
        seen = []
        for draw in rounds:
            index = int(result.answer[draw["question"]])
            arm = draw["alternatives"][index]
            seen.append(arm["flag"])
            for alt in draw["alternatives"]:
                (name,) = alt["questions"]
                assert name.endswith(alt["flag"])
                assert result.answer.get(name) == ("ok" if alt == arm else None)
        assert set(seen) == {"music", "sports", "travel"}
        assert "Seen True" in result["prompt"]["finish_user_prompt"].text


@pytest.mark.parametrize(
    "error",
    [
        "repeat",
        "wrong_flag",
        "extra_write",
        "read",
        "wrong_test",
        "out_of_scope",
        "no_change",
        "partial",
        "hidden",
    ],
)
def test_ambiguous_draws_remain_in_review(error):
    data, flow = source()
    outer = flow[1]
    draw = outer["Flow"][0]["Flow"][0]
    arm = draw["Flow"][0]
    if error == "repeat":
        draw["Flow"][0] = draw["Flow"][1]
    elif error == "wrong_flag":
        arm["Flow"][-1] = write("other", sports="True")
    elif error == "extra_write":
        flow.append(write("extra", music="other"))
    elif error == "read":
        data["SurveyElements"][0]["Payload"]["QuestionText"] = "${e://Field/music}"
    elif error == "wrong_test":
        arm["BranchLogic"]["0"]["0"]["Operator"] = "NotEqualTo"
    elif error == "no_change":
        arm["Flow"][-1] = write("other", music="False")
    elif error == "partial":
        outer["SubSet"] = 2
    elif error == "hidden":
        arm["BranchLogic"]["0"]["0"]["_HiddenExpression"] = True
    report = import_qsf(
        data, allocation_scope=None if error == "out_of_scope" else "test"
    )
    assert not any(p.get("kind") == "distinct_round" for p in report.assignments)
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
