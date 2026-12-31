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


@pytest.mark.parametrize("trailing", [False, True])
def test_mixed_declaration_preserves_default_across_group_and_skip(tmp_path, trailing):
    from edsl import Scenario
    from tests.surveys.test_qsf_stratified_allocation import field_and_block_source, run

    data, groups = field_and_block_source(False)
    elements = data["SurveyElements"]
    initial = write("initial", code="00")
    initial["EmbeddedData"].extend([
        dict(Type="Recipient", Field="visitor", VariableType="String"),
        dict(Type="Recipient", Field="Q_RecaptchaScore", VariableType="Scale"),
    ])
    elements[-1]["Payload"]["Flow"].insert(0, initial)
    elements[0]["Payload"]["QuestionText"] = "Hello ${e://Field/visitor}"
    elements[3]["Payload"]["QuestionText"] = "After ${e://Field/code}"
    for group in groups:
        if trailing:
            group["Flow"].reverse()

    report = import_qsf(data, allocation_scope=str(tmp_path))
    assert not any(d.feature in {"Randomizer", "BranchLogic", "PipedText"} for d in report.diagnostics)
    initial, pick = [a for a in report.assignments if "code" in a.get("fields", {})]
    assert pick["fields_after_blocks"] is trailing
    survey = Survey.from_dict(report.survey.to_dict())
    rows = run(survey.by(Scenario({"code": "wrong", "visitor": "001"})), [
        ("A", "Woman", ""), ("B", "Woman", ""), ("C", "Man", "")
    ])
    assert len(rows) == 3
    assert {r.answer.get(pick["question"]) for r in rows} == {"0", "1", None}
    for row in rows:
        values = row.answer
        arm = values.get(pick["question"])
        assert (arm is None) == (values["gender"] == "Man")
        assert values[initial["fields"]["code"]] == "00"
        saved = {None: "00", "0": "01", "1": "02"}[arm]
        assert values[pick["fields"]["code"]] == saved
        context = {name: {"answer": value} for name, value in values.items()}
        assert survey["end"].render(context).question_text == f"After {saved}"
        assert survey["gender"].render(context).question_text == "Hello 001"
        for i, page in enumerate(("control", "treatment")):
            assert (values.get(page) == "ok") == (arm == str(i))
            if arm == str(i):
                expected = "00" if trailing else saved
                assert survey[page].render(context).question_text == f"Code {expected}"


@pytest.mark.parametrize("bad", [
    dict(Field="CODE"), dict(Field="visitor", FlowOnly=True),
    dict(Field="visitor", DataVisibility={"Private": True}),
    dict(Field="visitor", VariableType="Other"),
])
def test_mixed_default_does_not_approve_ambiguous_or_hidden_declarations(bad):
    from tests.surveys.test_qsf_stratified_allocation import field_and_block_source

    data, _ = field_and_block_source(False)
    initial = write("initial", code="00")
    initial["EmbeddedData"].append(dict(Type="Recipient", **bad))
    data["SurveyElements"][-1]["Payload"]["Flow"].insert(0, initial)
    report = import_qsf(data, allocation_scope="study")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not report.survey._state_before_writes


def test_recipient_labels_are_lookup_keys_not_expressions(tmp_path):
    from edsl import Scenario
    from tests.surveys.test_qsf_stratified_allocation import field_and_block_source, run

    data, groups = field_and_block_source(False)
    keys = ["original group", "condition = 1", "condition = AI_Only"]
    for group in groups:
        group["Flow"][0]["EmbeddedData"].extend(
            dict(Type="Recipient", Field=key) for key in keys
        )
    report = import_qsf(data, allocation_scope=str(tmp_path))
    assert not report.diagnostics
    pick, = [a for a in report.assignments if a.get("kind") == "balanced_allocation"]
    assert "condition" not in pick["fields"]
    survey = Survey.from_dict(report.survey.to_dict())
    scenario = Scenario({"original group": "002", "condition": "other", "condition = 1": "003"})
    rows = run(survey.by(scenario), [("A", "Woman", ""), ("B", "Man", "")])
    assert len(rows) == 2
    for row in rows:
        assert [row.answer[pick["fields"][k]] for k in keys] == ["002", "003", ""]


@pytest.mark.parametrize("key", ["x = ", "Q_flag", "agent", "_private", "x = {{ answer }}", "x = 1 = 2"])
def test_invalid_recipient_label_keeps_draw_unresolved(key):
    from tests.surveys.test_qsf_stratified_allocation import field_and_block_source

    data, groups = field_and_block_source(False)
    groups[0]["Flow"][0]["EmbeddedData"].append(dict(Type="Recipient", Field=key))
    report = import_qsf(data, allocation_scope="study")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not report.survey._state_before_writes


def screened_groups():
    from tests.surveys.test_qsf_stratified_allocation import field_and_block_source

    data, arms = field_and_block_source(False)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    intro, gate, end = flow
    draw, = gate["Flow"]
    screen = branch("QIDgender", 2, [
        write("refusal", code="out"),
        {"Type": "EndSurvey", "FlowID": "FL_out"},
    ], "FL_screen")
    flow[:] = [intro, screen, draw, end]
    return data, flow, arms


@pytest.mark.parametrize("balanced", [True, False])
def test_screen_exit_and_later_group_draw_have_separate_codes(balanced):
    from tests.surveys.test_qsf_stratified_allocation import run

    data, flow, _ = screened_groups()
    flow[2]["EvenPresentation"] = balanced
    report = import_qsf(data, allocation_scope="study" if balanced else None)
    assert not report.diagnostics
    screen, draw = report.assignments
    assert screen["kind"] == "exit_literal_write"
    assert draw["prior_exit_writes"] == {"code": [screen["flow_id"]]}
    survey = Survey.from_dict(report.survey.to_dict())
    rows = run(survey, [("A", "Woman", ""), ("B", "Man", ""), ("C", "Woman", "")])
    selected = []
    for row in rows:
        answers = row.answer
        early = answers.get(screen["fields"]["code"])
        arm = answers.get(draw["question"])
        code = answers.get(draw["fields"]["code"])
        if answers["gender"] == "Man":
            assert early == "out" and arm is None and code is None
            assert answers.get("end") is None
        else:
            assert early is None and answers["end"] == "ok"
            assert code == {"0": "01", "1": "02"}[arm]
            shown = "control" if arm == "0" else "treatment"
            assert answers[shown] == "ok"
            assert survey[shown].render({draw["fields"]["code"]: {"answer": code}}).question_text == "Code " + code
            selected.append(arm)
    if balanced:
        assert sorted(selected) == ["0", "1"]


@pytest.mark.parametrize("problem", ["missing", "late", "case", "other_writer", "no_stop", "trailing"])
def test_screen_exit_cannot_justify_ambiguous_group_fields(problem):
    data, flow, arms = screened_groups()
    if problem == "missing":
        arms[0]["Flow"].pop(0)
    elif problem == "late":
        flow[1], flow[2] = flow[2], flow[1]
    elif problem == "case":
        flow[1]["Flow"][0]["EmbeddedData"][0]["Field"] = "Code"
    elif problem == "other_writer":
        flow.append(write("again", code="another"))
    elif problem == "no_stop":
        flow[1]["Flow"].pop()
    else:
        for arm in arms:
            arm["Flow"].reverse()
    report = import_qsf(data, allocation_scope="study")
    assert not any("prior_exit_writes" in p for p in report.assignments)
    if problem == "case":
        # These are distinct fields. The ordinary compiler handles both.
        first, draw = report.assignments
        assert first["fields"]["Code"] != draw["fields"]["code"]
    else:
        assert any(d.feature == "Randomizer" for d in report.diagnostics)


def test_passive_quota_review_preserves_explicit_screen_and_count_warning():
    data, flow, _ = screened_groups()
    data["SurveyElements"].append({
        "Element": "QO", "PrimaryAttribute": "QO_check",
        "Payload": {"QuotaAction": "ForBranching", "LogicType": "Cross", "Logic": []},
    })
    stop = flow[1]["Flow"][-1]
    stop.update(EndingType="Advanced", Options={"CountQuotas": "No", "SurveyTermination": "DefaultMessage"})
    report = import_qsf(data, allocation_scope="study")
    assert any(d.feature == "EndSurvey" and d.source_id == "FL_out" for d in report.diagnostics)
    assert any(d.feature == "QO" for d in report.diagnostics)
    assert [e["flow_id"] for e in report.flow_endings] == ["FL_out"]
    assert report.assignments[-1]["prior_exit_writes"] == {"code": ["FL_write_refusal"]}

    stop["Options"]["IgnoreResponse"] = "Yes"
    report = import_qsf(data, allocation_scope="study")
    assert not report.flow_endings
    assert not any("prior_exit_writes" in p for p in report.assignments)
