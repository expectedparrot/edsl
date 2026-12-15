"""Exposure-dependent values after nested, balanced block draws."""

import json

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_balanced_allocation import run
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_piped_writes import write
from tests.surveys.test_qsf_stratified_allocation import branch


def exposure(name, tag, *, negative=False, **fields):
    qid = "QID" + name
    node = branch(qid, 1, [write(tag, **fields)], "FL_if_" + tag)
    node["BranchLogic"]["0"]["0"].update(
        Operator="NotDisplayed" if negative else "Displayed",
        ChoiceLocator=f"q://{qid}/DisplayableQuestion/1",
    )
    return node


def source():
    data = instrument([[q] for q in ("red", "blue", "price", "quality", "plain", "end")])
    elements = data["SurveyElements"]
    for element in elements[:2]:
        element["Payload"].update(QuestionType="DB", Selector="TB")
    flow = elements[-1]["Payload"]["Flow"]
    stimulus = randomizer(flow[:2], "FL_color", SubSet=1, EvenPresentation=True)
    ratings = randomizer([
        {"Type": "Group", "FlowID": "FL_r" + str(i), "Flow": [item]}
        for i, item in enumerate(flow[2:4])
    ], "FL_ratings", EvenPresentation=True)
    arms = [
        {"Type": "Group", "FlowID": "FL_color_arm", "Flow": [
            stimulus, ratings,
            exposure("red", "red", color="red"),
            exposure("red", "other", negative=True, color="blue", alternate="blue"),
        ]},
        {"Type": "Group", "FlowID": "FL_plain_arm", "Flow": [
            flow[4], exposure("plain", "plain", color="plain"),
        ]},
    ]
    flow[:] = [
        randomizer(arms, "FL_parent", SubSet=1, EvenPresentation=True),
        exposure("price", "price", rated="yes"),
        flow[-1],
    ]
    return data


def test_terminal_writes_after_shuffled_ratings(tmp_path):
    report = import_qsf(source(), allocation_scope="study")
    assert [d.feature for d in report.diagnostics] == ["StimulusContext"] * 2
    plans = report.assignments
    fields = {k: v for p in plans if p["kind"] == "conditional_literal_write"
              for k, v in p["fields"].items()}
    path = tmp_path / "colors.ep"
    report.survey.save(str(path))
    results = run(Survey.load(str(path)), ["A", "B", "C", "D"])
    seen = []
    for row in results:
        answers = row.answer
        chosen, = [q for q in ("plain", "red", "blue") if answers.get(q)]
        seen.append(chosen)
        assert answers[fields["color"]] == chosen
        assert answers[fields["alternate"]] == ("blue" if chosen == "blue" else "")
        assert bool(answers.get("price")) == bool(answers.get("quality")) == (chosen != "plain")
        assert answers[fields["rated"]] == ("" if chosen == "plain" else "yes")
        assert answers["end"] == "ok"
    assert sorted(seen) == ["blue", "plain", "plain", "red"]


@pytest.mark.parametrize("balanced", [False, True])
def test_cli_links_assignment_to_terminal_writes(tmp_path, balanced):
    src = tmp_path / "colors.qsf"
    data = source()
    data["SurveyElements"][-1]["Payload"]["Flow"][0]["EvenPresentation"] = balanced
    src.write_text(json.dumps(data))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(src), "--allocation-scope", "study",
        "--output", str(tmp_path / "colors.ep"),
    ])
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)["data"]
    assert [(w["arm_flow_id"], w["branch_flow_id"]) for w in receipt["arm_writes"]] == [
        ("FL_color_arm", "FL_if_red"), ("FL_color_arm", "FL_if_other"),
        ("FL_plain_arm", "FL_if_plain"),
    ]
    if not balanced:
        assert all(a["flow_id"] != "FL_parent" for a in receipt["allocations"])
        return
    parent = next(a for a in receipt["allocations"] if a["flow_id"] == "FL_parent")
    assert [arm["write_branches"] for arm in parent["alternatives"]] == [
        ["FL_if_red", "FL_if_other"], ["FL_if_plain"]
    ]


@pytest.mark.parametrize("balanced", [True, False])
def test_interleaved_writes_feed_the_shuffled_pages_in_the_selected_arm(tmp_path, balanced):
    data = source()
    elements = data["SurveyElements"]
    parent = elements[-1]["Payload"]["Flow"][0]
    parent["EvenPresentation"] = balanced
    arm = parent["Flow"][0]["Flow"]
    arm.append(arm.pop(1))  # Both conditional writes precede the ratings.
    for page in elements[2:4]:
        page["Payload"]["QuestionText"] = "Rate ${e://Field/color}"
    report = import_qsf(data, allocation_scope="study")
    assert [d.feature for d in report.diagnostics] == ["StimulusContext"] * 2
    path = str(tmp_path / "colors.ep")
    report.survey.save(path, sync_coop=False)
    saved = Survey.load(path)
    colors = [p["fields"]["color"] for p in report.assignments
              if p.get("kind") == "conditional_literal_write" and "color" in p["fields"]]
    assert len(colors) == 3
    names = saved.question_names
    assert names.index(colors[1]) < names.index("price") < names.index(colors[2])
    results = run(saved, [str(i) for i in range(8)])
    assert len(results) == 8
    for row in results:
        answers = row.answer
        chosen, = [q for q in ("red", "blue", "plain") if answers.get(q)]
        assert answers[colors[-1]] == chosen
        for rating in ("price", "quality"):
            assert bool(answers.get(rating)) == (chosen != "plain")
            if chosen != "plain":
                assert answers[colors[1]] == chosen
                assert saved[rating].render({
                    name: {"answer": value} for name, value in answers.items()
                }).question_text == "Rate " + chosen


@pytest.mark.parametrize("problem", ["before_source", "collision", "pipe", "metadata"])
def test_unsafe_arm_writes_remain_for_review(problem):
    data = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    arm = flow[0]["Flow"][0]["Flow"]
    if problem == "before_source":
        arm.insert(0, arm.pop())
    elif problem == "collision":
        flow.append(write("again", Color="another"))
    elif problem == "pipe":
        arm[-1]["Flow"][0]["EmbeddedData"][0]["Value"] = "${e://Field/another}"
    else:
        arm[-1]["Options"] = {"Unknown": True}
    report = import_qsf(data, allocation_scope="study")
    assert any(d.feature == "Randomizer" and d.source_id == "FL_parent" for d in report.diagnostics)


@pytest.mark.parametrize("balanced", [False, True])
@pytest.mark.parametrize("trailing", [False, True])
def test_selected_group_shares_one_decision_with_fields_and_preserves_recipient(
    tmp_path, balanced, trailing
):
    from edsl import Scenario
    from tests.surveys.test_qsf_stratified_allocation import field_and_block_source, run

    data, arms = field_and_block_source(False)
    draw = data["SurveyElements"][-1]["Payload"]["Flow"][1]["Flow"][0]
    draw["EvenPresentation"] = balanced
    for arm in arms:
        arm["Flow"][0]["EmbeddedData"].append(
            dict(Field="visitor", Type="Recipient", VariableType="String")
        )
        if trailing:
            arm["Flow"].reverse()
    report = import_qsf(data, allocation_scope="study" if balanced else None)
    assert not report.diagnostics
    plan, = [p for p in report.assignments if "fields_after_blocks" in p]
    assert plan["fields_after_blocks"] is trailing
    assert plan["kind"] == ("balanced_allocation" if balanced else "uniform_block_assignment")
    path = str(tmp_path / "arms.ep")
    report.survey.save(path, sync_coop=False)
    saved = Survey.load(path)
    rows = run(
        saved.by(Scenario({"visitor": "001", "code": "incoming"})),
        [("A", "Woman", ""), ("B", "Woman", ""), ("C", "Man", "")],
    )
    assert len(rows) == 3
    for row in rows:
        answers = row.answer
        chosen = answers.get(plan["question"])
        if row.agent.traits["respondent_id"] == "C":
            assert chosen is None
            if not balanced:
                assert answers.get(plan["draw"]) is None
        else:
            assert chosen in ("0", "1")
            if not balanced:
                assert chosen == str(int(2 * answers[plan["draw"]]))
        assert (answers.get("control") == "ok") == (chosen == "0")
        assert (answers.get("treatment") == "ok") == (chosen == "1")
        assert answers[plan["fields"]["visitor"]] == "001"
        assert answers[plan["fields"]["code"]] == {
            None: "incoming", "0": "01", "1": "02"
        }[chosen]
        if chosen is not None:
            key = "control" if chosen == "0" else "treatment"
            shown = saved[key].render({
                name: {"answer": value} for name, value in answers.items()
            }).question_text
            assert ("incoming" if trailing else answers[plan["fields"]["code"]]) in shown


def test_uniform_draw_with_common_condition_writes_after_selected_pages():
    from edsl import Scenario
    from tests.surveys.test_qsf_stratified_allocation import field_and_block_source, run

    data, arms = field_and_block_source(False)
    root = data["SurveyElements"][-1]["Payload"]
    entry, gate, finish = root["Flow"]
    draw, = gate["Flow"]
    draw["EvenPresentation"] = False
    for arm in arms:
        arm.update(Type="Branch", BranchLogic=gate["BranchLogic"])
        arm["Flow"].reverse()
    root["Flow"] = [entry, draw, finish]
    report = import_qsf(data)
    assert not report.diagnostics
    plan, = [a for a in report.assignments if a.get("fields_after_blocks")]
    assert plan["kind"] == "uniform_block_assignment"
    saved = Survey.from_dict(report.survey.to_dict())
    rows = run(saved.by(Scenario({"code": "initial"})), [("A", "Woman", ""), ("B", "Man", "")])
    assert len(rows) == 2
    for row in rows:
        answers = row.answer
        code = answers[plan["fields"]["code"]]
        if row.agent.traits["respondent_id"] == "B":
            assert code == "initial"
            assert all(answers.get(k) is None for k in (plan["draw"], plan["question"], "control", "treatment"))
        else:
            arm = int(answers[plan["draw"]] >= 0.5)
            assert answers[plan["question"]] == str(arm)
            assert code == ("01", "02")[arm]
            assert answers[("control", "treatment")[arm]] == "ok"
            assert answers.get(("treatment", "control")[arm]) is None
