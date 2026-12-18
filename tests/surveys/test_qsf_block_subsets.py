from collections import Counter

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_stratified_allocation import branch, run


def source(even, conditional=False):
    data = instrument([["gender"], ["a1", "a2"], ["b1", "b2"], ["c1", "c2"], ["end"]])
    root = data["SurveyElements"][-1]["Payload"]
    entry, *arms, end = root["Flow"]
    data["SurveyElements"][0]["Payload"].update(
        QuestionType="MC",
        Selector="SAVR",
        ChoiceOrder=["1", "2"],
        Choices={"1": {"Display": "Woman"}, "2": {"Display": "Man"}},
    )
    draw = randomizer(arms, "FL_subset", SubSet=2, EvenPresentation=even)
    root["Flow"] = [
        entry,
        branch("QIDgender", 1, [draw], "FL_branch") if conditional else draw,
        end,
    ]
    return data


@pytest.mark.parametrize("even", [False, True])
def test_reopened_block_subset_preserves_members_and_pages(even):
    report = import_qsf(source(even), allocation_scope="study")
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    (order,) = survey.question_order["block_order"]
    assert order.get("sample_size", 3) == (3 if even else 2)
    allocation = next(
        (p for p in report.assignments if p.get("kind") == "balanced_block_subset"),
        None,
    )
    assert bool(allocation) == even
    observed = set()
    for seed in range(40):
        plan = survey.draw_question_plan(order_seed=seed, sampling_seed=seed)
        args = dict(order=plan["order"], unselected=plan["unselected"])
        answers = {allocation["question"]: "|0|2|"} if even else {}
        page = survey.next_group(answers=answers, **args)
        pages = []
        while not page["is_end"]:
            pages.append(page["question_names"])
            page = survey.next_group(page["group_name"], answers, **args)
        assert pages[0] == ["gender"] and pages[-1] == ["end"]
        middle = [p for p in pages[1:-1] if p[0] in {"a1", "b1", "c1"}]
        assert len(middle) == 2 and all(p == [p[0], p[0][0] + "2"] for p in middle)
        observed.add(tuple(p[0] for p in middle))
    assert len(observed) == (2 if even else 6)


def test_conditional_allocation_counts_only_reached_respondents(tmp_path):
    report = import_qsf(source(True, conditional=True), allocation_scope="study")
    assert not report.diagnostics
    (plan,) = [
        p for p in report.assignments if p.get("kind") == "balanced_block_subset"
    ]
    path = str(tmp_path / "study.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    profiles = [(str(i), "Woman" if i < 6 else "Man", None) for i in range(8)]
    results = run(survey, profiles)
    counts = Counter()
    for row in results:
        included = set()
        for i, names in enumerate((("a1", "a2"), ("b1", "b2"), ("c1", "c2"))):
            answers = [row.answer.get(n) for n in names]
            assert answers in (["ok", "ok"], [None, None])
            if answers[0]:
                included.add(str(i))
        assert row.answer["end"] == "ok"
        recorded = row.answer.get(plan["question"])
        if row.answer["gender"] == "Woman":
            assert len(included) == 2 and included == set(
                recorded.strip("|").split("|")
            )
            counts.update(included)
        else:
            assert not included and recorded is None
    assert counts == {"0": 4, "1": 4, "2": 4}
    events = [
        e
        for b in results.shared_state["bindings"]
        for e in b["events"]
        if e["kind"] == "write"
    ]
    assert len(events) == 6
    retry = run(survey, profiles[:1])
    assert retry[0].answer[plan["question"]] == next(
        r.answer[plan["question"]]
        for r in results
        if r.agent.traits["respondent_id"] == "0"
    )
    assert all(
        e["status"] == "noop"
        for b in retry.shared_state["bindings"]
        for e in b["events"]
        if e["kind"] == "write"
    )


def nested_source(outer_count, outer_even, inner_count, inner_even):
    data = instrument([["a"], ["b"], ["c"], ["d"], ["e"], ["end"]])
    root = data["SurveyElements"][-1]["Payload"]
    a, b, c, d, e, end = root["Flow"]
    inner = randomizer([a, b, c], "FL_inner", SubSet=inner_count, EvenPresentation=inner_even)
    outer = randomizer([inner, d, e], "FL_outer", SubSet=outer_count, EvenPresentation=outer_even)
    root["Flow"] = [outer, end]
    return data


@pytest.mark.parametrize("outer_count,inner_count", [(3, 2), (2, 1), (2, 2), (1, 2)])
@pytest.mark.parametrize("outer_even,inner_even", [(True, True), (False, True), (True, False), (False, False)])
def test_nested_draws_run_only_for_reached_arms(outer_count, inner_count, outer_even, inner_even):
    data = nested_source(outer_count, outer_even, inner_count, inner_even)
    report = import_qsf(data, allocation_scope="nested")
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    gates = {
        plan["flow_id"]: plan["question"] for plan in report.assignments
        if plan.get("kind") in ("balanced_block_subset", "balanced_allocation")
    }
    assert ("FL_outer" in gates) == (outer_even and outer_count < 3)
    assert ("FL_inner" in gates) == inner_even
    results = run(survey, [(str(i), "Woman", None) for i in range(9)])
    counts = Counter()
    for row in results:
        answered = {q for q in "abcde" if row.answer.get(q) == "ok"}
        inner = answered.intersection("abc")
        assert row.answer["end"] == "ok"
        assert len(inner) in (0, inner_count)
        assert len(answered - inner) + bool(inner) == outer_count
        if inner_even:
            gate = row.answer.get(gates["FL_inner"])
            assert (gate is not None) == bool(inner)
            if gate is not None:
                assert {int(i) for i in gate.strip("|").split("|")} == {
                    "abc".index(q) for q in inner
                }
        if "FL_outer" in gates:
            chosen = row.answer[gates["FL_outer"]].strip("|").split("|")
            assert ("0" in chosen) == bool(inner)
        counts.update(inner)
    if inner_even:
        assert max(counts[q] for q in "abc") - min(counts[q] for q in "abc") <= 1


def test_nested_sampling_preserves_each_occurrence_and_replays_page_order():
    data = nested_source(3, False, 2, False)
    first, second = data["SurveyElements"][-1]["Payload"]["Flow"][0]["Flow"][:2]
    # The same block may be reached in both draws under distinct flow IDs.
    second["ID"] = first["Flow"][0]["ID"]
    report = import_qsf(data)
    assert not report.diagnostics
    copies = [q["edsl_names"][0] for q in report.questions if q["qid"] == "QIDa"]
    assert len(set(copies)) == 2
    survey = Survey.from_dict(report.survey.to_dict())
    seen = set()
    for seed in range(60):
        plan = survey.draw_question_plan(order_seed=seed, sampling_seed=seed)
        assert plan == report.survey.draw_question_plan(order_seed=seed, sampling_seed=seed)
        order = plan["order"]
        assert order[-1] == "end" and copies[1] in order and "e" in order
        selected = [q for q in order if q in (copies[0], "b", "c")]
        assert len(selected) == 2
        assert order.index(selected[1]) == order.index(selected[0]) + 1
        seen.add(tuple(selected))
    assert len(seen) == 6


@pytest.mark.parametrize("change", ["scope", "count", "action", "custom"])
def test_nested_sample_with_unresolved_policy_cannot_commit_parent_order(change):
    data = nested_source(3, False, 2, True)
    inner = data["SurveyElements"][-1]["Payload"]["Flow"][0]["Flow"][0]
    if change == "count":
        inner["Count"] = 1
    elif change == "action":
        inner["Flow"][0] = {"Type": "WebService", "FlowID": "FL_call"}
    elif change == "custom":
        inner["ExtraSetting"] = True
    report = import_qsf(data, allocation_scope=None if change == "scope" else "study")
    assert any(d.feature == "Randomizer" and d.source_id == "FL_outer" for d in report.diagnostics)
    assert not any(p.get("source_id") == "FL_outer" for p in report.assignments)


def test_nested_reservation_with_another_snapshot_consumer_requires_order():
    from edsl.surveys.dag.execution import execution_dependencies

    report = import_qsf(nested_source(3, True, 2, True), allocation_scope="study")
    survey = Survey.from_dict(report.survey.to_dict())
    gate = next(iter(survey._state_reads))
    assert gate not in execution_dependencies(survey, written_order=False).get("d", ())
    survey["d"].question_text = "{{ shared_state.extra }}"
    assert gate in execution_dependencies(survey, written_order=False)["d"]


@pytest.mark.parametrize("change", ["single", "several", "dynamic", "stale"])
def test_single_static_form_field_does_not_obstruct_a_nested_shuffle(change):
    data = nested_source(3, False, 2, False)
    field = data["SurveyElements"][0]["Payload"]
    field.update(
        Selector="FORM", Choices={"3": {"Display": "Name"}}, ChoiceOrder=[3],
        Randomization={"Type": "All", "Advanced": None, "TotalRandSubset": ""},
    )
    if change == "several":
        field["Choices"]["4"] = {"Display": "City"}
        field["ChoiceOrder"].append(4)
    elif change == "dynamic":
        field["DynamicChoices"] = {"Locator": "q://QIDprior/SelectedChoices"}
    elif change == "stale":
        field["ChoiceOrder"] = [4]
    report = import_qsf(data)
    unresolved = {d.feature for d in report.diagnostics}
    assert ("Randomization" in unresolved) == (change != "single")
    assert ("Randomizer" in unresolved) == (change != "single")
    if change == "single":
        assert len(report.survey.question_order["block_order"]) == 2


def grouped_membership():
    data = instrument([["a"], ["b"], ["c"], ["d"], ["e"], ["f"], ["debrief"]])
    root = data["SurveyElements"][-1]["Payload"]
    steps = root["Flow"]
    groups = []
    for i in range(3):
        flag = dict(Type="EmbeddedData", FlowID=f"flag{i}", EmbeddedData=[
            dict(Type="Custom", Field=f"shown{i}", Value="yes")
        ])
        pages = randomizer(steps[2*i:2*i+2], f"inner{i}", SubSet=1, EvenPresentation=True)
        groups.append(dict(Type="Group", FlowID=f"arm{i}", Flow=[flag, pages]))
    root["Flow"] = [randomizer(groups, "outer", SubSet=2, EvenPresentation=True), steps[-1]]
    data["SurveyElements"][6]["Payload"]["DisplayLogic"] = {
        "Type": "BooleanExpression", "0": {"Type": "If", "0": dict(
            Type="Expression", LogicType="EmbeddedField", LeftOperand="shown0",
            Operator="EqualTo", RightOperand="yes",
        )},
    }
    return data


def test_group_flags_and_nested_draws_follow_the_same_membership(tmp_path):
    from tests.surveys.test_qsf_balanced_allocation import run as run_agents

    report = import_qsf(grouped_membership(), allocation_scope="grouped")
    assert not report.diagnostics
    path = str(tmp_path / "grouped.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    gates = {a["flow_id"]: a for a in report.assignments if a.get("question")}
    assert len({a["state_id"] for a in gates.values()}) == len(gates) == 4
    outer = gates["outer"]
    assert outer["kind"] == "balanced_block_subset"
    names = ["ab", "cd", "ef"]
    visits = Counter()
    for row in run_agents(survey, [f"reader-{i}" for i in range(6)]):
        chosen = row.answer[outer["question"]].strip("|").split("|")
        assert len(set(chosen)) == 2
        for i, pair in enumerate(names):
            selected = str(i) in chosen
            gate = gates[f"inner{i}"]["question"]
            assert row.answer[outer["fields"][f"shown{i}"]] == ("yes" if selected else "")
            inner = row.answer.get(gate)
            assert inner in (("0", "1") if selected else (None,))
            for j, name in enumerate(pair):
                assert row.answer.get(name) == ("ok" if inner == str(j) else None)
                visits[name] += int(inner == str(j))
        assert row.answer.get("debrief") == ("ok" if "0" in chosen else None)
    assert set(visits.values()) == {2}


@pytest.mark.parametrize("case", ["mixed", "later", "writer", "read", "metadata", "scope", "exit"])
def test_group_flags_require_independent_leading_writes(case):
    data = grouped_membership()
    first, second, _ = data["SurveyElements"][-1]["Payload"]["Flow"][0]["Flow"]
    if case == "mixed":
        first["Flow"].pop(0)
    if case == "later":
        second["Flow"].reverse()
    if case == "writer":
        second["Flow"][0]["EmbeddedData"][0]["Field"] = "shown0"
    if case == "read":
        data["SurveyElements"][2]["Payload"]["QuestionText"] = "Was it ${e://Field/shown0}?"
    if case == "metadata":
        first["ExtraAction"] = True
    if case == "exit":
        block = data["SurveyElements"][-2]["Payload"][0]
        block["BlockElements"][0]["SkipLogic"] = [{"SkipToDestination": "ENDOFSURVEY"}]
    report = import_qsf(data, allocation_scope=None if case == "scope" else "grouped")
    assert any(d.feature == "Randomizer" and d.source_id == "outer" for d in report.diagnostics)
    assert not any(a.get("flow_id") == "outer" and a.get("fields") for a in report.assignments)


def shuffled_tasks(leading):
    data = instrument([["intro"], ["a"], ["b"], ["other"], ["debrief"]])
    root = data["SurveyElements"][-1]["Payload"]
    intro, a, b, other, debrief = root["Flow"]
    arms = []
    for value, block in zip(("a", "b"), (a, b)):
        write = dict(Type="EmbeddedData", FlowID="set_" + value,
                     EmbeddedData=[dict(Type="Custom", Field="condition", Value=value)])
        arms.append(dict(Type="Group", FlowID="arm_" + value,
                         Flow=[write, block] if leading else [block, write]))
    draw = randomizer(arms, "inner", SubSet=1, EvenPresentation=True)
    task = dict(Type="Group", FlowID="task", Flow=[intro, draw])
    root["Flow"] = [randomizer([task, other], "shuffle", EvenPresentation=True), debrief]
    data["SurveyElements"][4]["Payload"]["DisplayLogic"] = {
        "Type": "BooleanExpression", "0": {"Type": "If", "0": dict(
            Type="Expression", LogicType="EmbeddedField", LeftOperand="condition",
            Operator="EqualTo", RightOperand="a",
        )},
    }
    return data


@pytest.mark.parametrize("leading", [True, False])
def test_condition_stays_in_shuffled_task_at_its_authored_position(leading):
    from tests.surveys.test_qsf_balanced_allocation import run as run_agents

    report = import_qsf(shuffled_tasks(leading), allocation_scope="shuffled")
    assert not report.diagnostics
    inner, = [p for p in report.assignments if p["flow_id"] == "inner"]
    field = inner["fields"]["condition"]
    survey = Survey.from_dict(report.survey.to_dict())
    orders = set()
    for seed in range(16):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        orders.add(order.index("other") < order.index("intro"))
        assert order.index("intro") < order.index(inner["question"]) < order.index(field)
        assert all((order.index(field) < order.index(page)) == leading for page in ("a", "b"))
        assert order[-1] == "debrief"
    assert orders == {True, False}
    for row in run_agents(survey, [f"reader-{i}" for i in range(6)]):
        choice = "ab"[int(row.answer[inner["question"]])]
        assert row.answer[field] == choice
        assert row.answer.get("debrief") == ("ok" if choice == "a" else None)
        assert [k for k in "ab" if row.answer.get(k)] == [choice]


def test_condition_in_shuffled_sibling_requires_position_aware_read():
    data = shuffled_tasks(False)
    data["SurveyElements"][3]["Payload"]["QuestionText"] = "${e://Field/condition}"
    report = import_qsf(data, allocation_scope="shuffled")
    assert any(d.feature == "Randomizer" and d.source_id == "shuffle" for d in report.diagnostics)
