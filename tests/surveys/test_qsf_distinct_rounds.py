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


def display_source():
    data = instrument([["story_a"], ["story_b"], ["finish"]])
    elements = data["SurveyElements"]
    for q in elements[:2]:
        q["Payload"].update(QuestionType="DB", Selector="TB")
    flow = elements[-1]["Payload"]["Flow"]
    draws = []
    for i in range(2):
        arms = []
        for j, q in enumerate(elements[:2]):
            qid = q["PrimaryAttribute"]
            gate = dict(
                Type="Expression",
                LogicType="Question",
                QuestionID=qid,
                Operator="NotDisplayed",
                ChoiceLocator=f"q://{qid}/DisplayableQuestion/1",
            )
            arms.append(
                dict(
                    Type="Branch",
                    FlowID=f"FL_arm_{i}_{j}",
                    BranchLogic={
                        "Type": "BooleanExpression",
                        "0": {"Type": "If", "0": gate},
                    },
                    Flow=[dict(flow[j], FlowID=f"FL_show_{i}_{j}")],
                )
            )
        draws.append(
            randomizer(
                arms if i else list(reversed(arms)),
                name=f"FL_draw_{i}",
                SubSet=1,
                EvenPresentation=True,
            )
        )
    flow[:] = [randomizer(draws), flow[-1]]
    return data, flow


def test_retire_displayed_stories_in_shuffled_rounds(tmp_path):
    data, _ = display_source()
    report = import_qsf(data, allocation_scope=str(tmp_path))
    rounds = [a for a in report.assignments if a["kind"] == "display_round"]
    assert len(rounds) == 2
    survey = Survey.from_dict(report.survey.to_dict())
    for result in run(survey, ["first", "second"]):
        seen = set()
        for draw in rounds:
            arm = draw["alternatives"][int(result.answer[draw["question"]])]
            seen.add(arm["displayed_question"])
            assert arm["unseen_questions"] == [arm["displayed_question"]]
            assert result.answer[arm["questions"][0]] == "continued"
        assert seen == {"QIDstory_a", "QIDstory_b"}


@pytest.mark.parametrize(
    "error", ["external", "conditional", "wrong", "positive", "hidden", "missing_scope"]
)
def test_unsafe_display_rounds_remain_in_review(error):
    data, flow = display_source()
    arm = flow[0]["Flow"][1]["Flow"][0]
    gate = arm["BranchLogic"]["0"]["0"]
    if error == "external":
        flow.append(dict(arm["Flow"][0], FlowID="FL_repeat"))
    elif error == "conditional":
        data["SurveyElements"][0]["Payload"]["DisplayLogic"] = arm["BranchLogic"]
    elif error == "wrong":
        arm["Flow"][0]["ID"] = "BL_1"
    elif error == "positive":
        gate["Operator"] = "Displayed"
    elif error == "hidden":
        gate["_HiddenExpression"] = True
    report = import_qsf(
        data, allocation_scope=None if error == "missing_scope" else "test"
    )
    assert not any(a["kind"] == "display_round" for a in report.assignments)
    assert any(d.feature == "Randomizer" for d in report.diagnostics)


def unseen_pools():
    pools = (("one", "two", "three"), ("red", "blue"))
    groups = [pools[i] for i in (0, 1, 0, 1)]
    data = instrument(
        [[f"topic_{i}_{key}"] for i, pool in enumerate(groups) for key in pool]
        + [["finish"]]
    )
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    draws = []
    for i, pool in enumerate(groups):
        choices = []
        for key in pool:
            gate = dict(
                Type="Expression",
                LogicType="EmbeddedField",
                Operator="NotEqualTo",
                LeftOperand=key,
                RightOperand="Seen",
            )
            group = dict(
                Type="Group",
                FlowID=f"FL_group_{i}_{key}",
                Flow=[flow.pop(0), write(f"{i}_{key}", **{key: "Seen"})],
            )
            choices.append(
                dict(
                    Type="Branch",
                    FlowID=f"FL_branch_{i}_{key}",
                    Flow=[group],
                    BranchLogic={
                        "Type": "BooleanExpression",
                        "0": {"Type": "If", "0": gate},
                    },
                )
            )
        if i >= 2:
            choices.reverse()
        draws.append(
            randomizer(choices, f"FL_draw_{i}", SubSet=1, EvenPresentation=True)
        )
    flow.insert(0, randomizer(draws))
    return data, flow


def test_interleaved_pools_keep_separate_ledgers_and_retire_only_the_selected_topics(
    tmp_path,
):
    data, _ = unseen_pools()
    report = import_qsf(data, allocation_scope=str(tmp_path))
    assert not report.diagnostics
    rounds = [p for p in report.assignments if p.get("kind") == "distinct_round"]
    (completed,) = [
        p for p in report.assignments if p.get("kind") == "round_completion"
    ]
    assert len(rounds) == 4
    assert rounds[0]["state_id"] == rounds[2]["state_id"]
    assert rounds[1]["state_id"] == rounds[3]["state_id"]
    assert rounds[0]["state_id"] != rounds[1]["state_id"]
    survey = Survey.from_dict(report.survey.to_dict())
    results = run(survey, [f"id{i}" for i in range(4)])
    for result in results:
        chosen = set()
        for draw in rounds:
            arm = draw["alternatives"][int(result.answer[draw["question"]])]
            assert arm["flag"] not in chosen
            chosen.add(arm["flag"])
            for alt in draw["alternatives"]:
                (name,) = alt["questions"]
                assert name.endswith(alt["flag"])
                assert result.answer.get(name) == ("ok" if alt == arm else None)
        assert {"red", "blue"} <= chosen
        for key, name in completed["fields"].items():
            assert result.answer[name] == ("Seen" if key in chosen else "")


@pytest.mark.parametrize(
    "case", ["overlap", "wrong_marker", "reader", "default", "exit", "missing_scope"]
)
def test_unproven_unseen_pools_stay_in_review(case):
    data, flow = unseen_pools()
    arm = flow[0]["Flow"][0]["Flow"][0]
    write_node = arm["Flow"][0]["Flow"][-1]
    if case == "overlap":
        arm["BranchLogic"]["0"]["0"]["LeftOperand"] = "red"
        write_node["EmbeddedData"][0]["Field"] = "red"
    elif case == "wrong_marker":
        write_node["EmbeddedData"][0]["Value"] = "Other"
    elif case == "reader":
        data["SurveyElements"][0]["Payload"]["QuestionText"] = "Seen ${e://Field/one}"
    elif case == "default":
        flow.insert(0, write("existing", one="Seen"))
    elif case == "exit":
        data["SurveyElements"][0]["Payload"]["SkipLogic"] = [{"Condition": "Selected"}]
    report = import_qsf(
        data, allocation_scope=None if case == "missing_scope" else "test"
    )
    assert not any(p.get("kind") == "distinct_round" for p in report.assignments)
