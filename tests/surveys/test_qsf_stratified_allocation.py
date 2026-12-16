"""Answer-based QSF branches allocate only in the reached stratum."""

from collections import Counter
from copy import deepcopy
import json

from click.testing import CliRunner
import pytest

from edsl import Agent, AgentList, Model, Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer


def branch(qid, choice, children, flow_id):
    return {
        "Type": "Branch",
        "FlowID": flow_id,
        "BranchLogic": {
            "Type": "BooleanExpression",
            "0": {
                "Type": "If",
                "0": {
                    "Type": "Expression",
                    "LogicType": "Question",
                    "QuestionID": qid,
                    "QuestionIsInLoop": "no",
                    "Operator": "Selected",
                    "ChoiceLocator": f"q://{qid}/SelectableChoice/{choice}",
                },
            },
        },
        "Flow": children,
    }


def source(nested=False):
    data = instrument(
        [
            ["gender", "age"] if nested else ["gender"],
            ["control"],
            ["treatment"],
            ["end"],
        ]
    )
    categories = {
        "gender": ["Woman", "Man", "Nonbinary", "Prefer not to answer"],
        "age": ["Younger", "Older"],
    }
    for e in data["SurveyElements"]:
        q = e.get("Payload", {})
        if e["Element"] == "SQ" and q["DataExportTag"] in categories:
            options = categories[q["DataExportTag"]]
            q.update(
                QuestionType="MC",
                Selector="SAVR",
                ChoiceOrder=[str(i) for i in range(1, len(options) + 1)],
                Choices={str(i): {"Display": x} for i, x in enumerate(options, 1)},
            )
    root = data["SurveyElements"][-1]["Payload"]
    intro, a, b, end = root["Flow"]
    branches = []
    for gender in range(1, 4):
        children = []
        for age in [1, 2] if nested else [None]:
            key = f"{gender}_{age}"
            blocks = [dict(a, FlowID=f"FL_a_{key}"), dict(b, FlowID=f"FL_b_{key}")]
            draw = randomizer(blocks, f"FL_draw_{key}", SubSet=1, EvenPresentation=True)
            children.append(
                branch("QIDage", age, [draw], f"FL_age_{key}") if nested else draw
            )
        branches.append(branch("QIDgender", gender, children, f"FL_gender_{gender}"))
    root["Flow"] = [intro, *branches, end]
    return data


def answer(self, question, scenario):
    if question.question_name in ("gender", "age"):
        return self.traits[f"scripted_{question.question_name}"]
    return "ok"


def run(survey, profiles):
    people = AgentList()
    for rid, gender, age in profiles:
        person = Agent(
            traits={
                "respondent_id": rid,
                "scripted_gender": gender,
                "scripted_age": age,
            }
        )
        person.add_direct_question_answering_method(answer)
        people.append(person)
    return (
        survey.by(people)
        .by(Model("test"))
        .run(
            cache=False,
            disable_remote_inference=True,
            disable_remote_cache=True,
            progress_bar=False,
            stop_on_exceptions=True,
        )
    )


@pytest.mark.parametrize("nested", [False, True])
def test_answer_based_strata_balance_independently_and_skip_other_ledgers(
    tmp_path, nested
):
    report = import_qsf(source(nested), allocation_scope="study")
    assert report.diagnostics == []
    assert len(report.assignments) == (6 if nested else 3)
    assert all(a["eligibility"] for a in report.assignments)
    path = tmp_path / "stratified.ep"
    report.survey.save(str(path))
    survey = Survey.load(str(path))
    profiles = []
    for gi, gender in enumerate(["Woman", "Man", "Nonbinary", "Prefer not to answer"]):
        for age in ["Younger", "Older"] if nested else ["Younger"]:
            profiles.extend((f"{gender}-{age}-{i}", gender, age) for i in range(gi + 3))
    results = run(survey, profiles)
    by_stratum = {}
    original = {}
    for row in results:
        reached = [
            (a, row.answer.get(a["question"]))
            for a in report.assignments
            if row.answer.get(a["question"]) is not None
        ]
        gender = row.answer["gender"]
        assert len(reached) == (0 if gender == "Prefer not to answer" else 1)
        assert row.answer["end"] == "ok"
        if reached:
            audit, selected = reached[0]
            key = (gender, row.answer.get("age"))
            by_stratum.setdefault(key, Counter())[selected] += 1
            original[row.agent.traits["respondent_id"]] = (audit["question"], selected)
        for audit in report.assignments:
            selected = row.answer.get(audit["question"])
            for alt in audit["alternatives"]:
                for name in alt["questions"]:
                    expected = selected == alt["alternative"]
                    assert (
                        row["randomization"]["exposure_events"][name]["answered"]
                        == expected
                    )
                    assert row.answer.get(name) == ("ok" if expected else None)
    assert len(by_stratum) == (6 if nested else 3)
    for counts in by_stratum.values():
        assert abs(counts["0"] - counts["1"]) <= 1
    # Writes must belong only to respondents whose answers entered that branch.
    for binding in results.shared_state["bindings"]:
        audit = next(
            a for a in report.assignments if a["state_id"] == binding["state_id"]
        )
        writes = [e for e in binding["events"] if e["kind"] == "write"]
        assert writes
        state = writes[-1]["state"][audit["machine"]]
        expected = {
            rid: selected
            for rid, (question, selected) in original.items()
            if question == audit["question"]
        }
        assert state["assignments"] == expected
        assert sum(state["counts"].values()) == len(expected)
    repeated = run(Survey.load(str(path)), profiles[:2])
    for row in repeated:
        name, selected = original[row.agent.traits["respondent_id"]]
        assert row.answer[name] == selected
    assert all(
        e["status"] == "noop"
        for b in repeated.shared_state["bindings"]
        for e in b["events"]
        if e["kind"] == "write"
    )


@pytest.mark.parametrize("nested", [False, True])
def test_unbalanced_draw_in_a_false_branch_shows_no_alternative(nested):
    data = source(nested)

    def make_unbalanced(node):
        if node["Type"] == "BlockRandomizer":
            node["EvenPresentation"] = False
        for child in node.get("Flow", []):
            make_unbalanced(child)

    make_unbalanced(data["SurveyElements"][-1]["Payload"])
    report = import_qsf(data)
    assert report.diagnostics == []
    survey = report.survey
    # The fourth gender has no branch, so this person reaches no draw.
    results = run(
        survey,
        [("in", "Woman", "Younger"), ("out", "Prefer not to answer", "Younger")],
    )
    arms = {
        result.agent.traits["respondent_id"]: [
            name
            for name in survey.question_names
            if name.startswith(("control", "treatment"))
            and result.answer.get(name) is not None
        ]
        for result in results
    }
    assert len(arms["in"]) == 1
    assert arms["out"] == []


def test_unsupported_branch_never_installs_an_unconditional_allocator():
    data = source()
    logic = data["SurveyElements"][-1]["Payload"]["Flow"][1]["BranchLogic"]
    logic["0"]["0"]["Operator"] = "UnknownPredicate"
    report = import_qsf(data, allocation_scope="study")
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
    assert len(report.assignments) == 2
    with pytest.raises(ValueError):
        report.as_survey(strict=True)


def test_conditional_cli_import_passes_strict_and_reports_eligibility(tmp_path):
    path, output = tmp_path / "source.qsf", tmp_path / "survey.ep"
    path.write_text(json.dumps(source()))
    reply = CliRunner().invoke(
        app,
        [
            "surveys",
            "import-qsf",
            str(path),
            "--output",
            str(output),
            "--allocation-scope",
            "study",
            "--strict",
        ],
    )
    assert reply.exit_code == 0, reply.output
    guide = "ep skills show edsl-shared-state --reference references/stratified-randomizers.md"
    assert guide in json.loads(reply.output)["data"]["randomization_guides"]
    shown = CliRunner().invoke(app, ["surveys", "show", str(output)])
    assert shown.exit_code == 0, shown.output
    assert guide in json.loads(shown.output)["data"]["randomization_guides"]
    allocations = json.loads(reply.output)["data"]["allocations"]
    assert len(allocations) == 3 and all(a["eligibility"] for a in allocations)


def test_local_model_exposes_only_the_chosen_treatment():
    report = import_qsf(source(), allocation_scope="study")
    survey = report.as_survey(strict=True)
    for gender in ["Woman", "Man", "Prefer not to answer"]:
        replies = {name: "ok" for name in survey.question_names}
        replies["gender"] = json.dumps(gender)
        results = (
            survey.by(Agent(traits={"respondent_id": gender}))
            .by(Model("test", canned_response=replies))
            .run(
                cache=False,
                disable_remote_inference=True,
                disable_remote_cache=True,
                progress_bar=False,
                stop_on_exceptions=True,
            )
        )
        row = results[0]
        assert row.answer["gender"] == gender
        for audit in report.assignments:
            selected = row.answer.get(audit["question"])
            for alt in audit["alternatives"]:
                for name in alt["questions"]:
                    assert row["randomization"]["exposure_events"][name][
                        "presented"
                    ] == (selected == alt["alternative"])


def test_overlapping_authored_branches_are_not_made_exclusive():
    data = source()
    branches = data["SurveyElements"][-1]["Payload"]["Flow"]
    branches[2]["BranchLogic"] = deepcopy(branches[1]["BranchLogic"])
    report = import_qsf(data, allocation_scope="study")
    assert report.diagnostics == []
    results = run(report.survey, [("one", "Woman", "Younger")])
    assert [
        results[0].answer.get(a["question"]) is not None for a in report.assignments
    ] == [True, True, False]


def test_declined_answer_creates_no_allocation_events():
    report = import_qsf(source(), allocation_scope="study")
    results = run(report.survey, [("one", "Prefer not to answer", "Younger")])
    assert results[0].answer["end"] == "ok"
    assert all(not binding["events"] for binding in results.shared_state["bindings"])


@pytest.mark.parametrize("operator", ["Empty", "EqualTo"])
@pytest.mark.parametrize(("even", "count"), [(True, 1), (False, 1), (True, 2)])
def test_conditional_embedded_rows_only_allocate_for_eligible_respondents(
    tmp_path, even, count, operator
):
    data = source()
    root = data["SurveyElements"][-1]["Payload"]
    first, eligible, _, _, end = root["Flow"]
    options = [
        {
            "Type": "EmbeddedData",
            "FlowID": "FL_row_" + code,
            "EmbeddedData": [
                {"Field": "code", "Value": code},
                {"Field": "label", "Value": label},
            ],
        }
        for code, label in [("01", "red"), ("02", "blue")]
    ]
    eligible["Flow"] = [
        randomizer(options, "FL_draw", SubSet=count, EvenPresentation=even)
    ]
    chosen = branch(
        "QIDgender",
        1,
        [{"Type": "Block", "ID": "BL_2", "FlowID": "FL_treated"}],
        "FL_chosen",
    )
    chosen["BranchLogic"]["0"]["0"] = {
        "Type": "Expression",
        "LogicType": "EmbeddedField",
        "LeftOperand": "code",
        "Operator": "EqualTo",
        "RightOperand": "01",
    }
    blank = deepcopy(chosen)
    blank["FlowID"] = "FL_empty"
    blank["Flow"] = [{"Type": "Block", "ID": "BL_1", "FlowID": "FL_unassigned"}]
    blank_test = blank["BranchLogic"]["0"]["0"]
    blank_test["Operator"] = operator
    if operator == "Empty":
        blank_test.pop("RightOperand")
    else:
        blank_test["RightOperand"] = ""
    root["Flow"] = [first, eligible, chosen, blank, end]
    report = import_qsf(data, allocation_scope="study")
    assert report.diagnostics == []
    assert report.scenario_list is None
    (allocation,) = report.assignments
    assert allocation["eligibility"]
    fields = allocation["fields"]
    draw = (
        allocation["write_order"]
        if count == 2
        else allocation["question" if even else "draw"]
    )
    path = str(tmp_path / "conditional.ep")
    report.survey.save(path, sync_coop=False)
    profiles = [(str(i), "Woman" if i < 4 else "Man", None) for i in range(8)]
    results = run(Survey.git.load(path, sync_coop=False), profiles)
    codes = Counter()
    for row in results:
        reached = row.answer["gender"] == "Woman"
        code = row.answer[fields["code"]]
        assert row.answer["end"] == "ok"
        assert (row.answer.get("treatment") == "ok") == (code == "01")
        assert (row.answer.get("control") == "ok") == (not reached)
        if reached:
            codes[code] += 1
            assert row.answer[fields["label"]] == {"01": "red", "02": "blue"}[code]
        else:
            assert code == row.answer[fields["label"]] == ""
            assert row.answer.get(draw) is None
    assert sum(codes.values()) == 4
    if even and count == 1:
        assert codes == {"01": 2, "02": 2}
        events = results.shared_state["bindings"][0]["events"]
        assignments = [e for e in events if e["kind"] == "write"][-1]["state"][
            allocation["machine"]
        ]["assignments"]
        assert set(assignments) == {str(i) for i in range(4)}

    eligible["BranchLogic"]["0"]["0"]["Operator"] = "Unknown"
    assert not import_qsf(data, allocation_scope="study").assignments


def field_and_block_source(at_entry):
    data = source()
    root = data["SurveyElements"][-1]["Payload"]
    intro, eligible, _, _, end = root["Flow"]
    groups = []
    for i, name in enumerate(("control", "treatment")):
        code = "01" if at_entry else f"0{i+1}"
        groups.append(
            {
                "Type": "Group",
                "FlowID": f"FL_arm_{i}",
                "Flow": [
                    {
                        "Type": "EmbeddedData",
                        "FlowID": f"FL_fields_{i}",
                        "EmbeddedData": [{"Field": "code", "Value": code}],
                    },
                    {"Type": "Standard", "ID": f"BL_{i+1}", "FlowID": f"FL_pages_{i}"},
                ],
            }
        )
        next(
            e
            for e in data["SurveyElements"]
            if e.get("PrimaryAttribute") == "QID" + name
        )["Payload"]["QuestionText"] = "Code ${e://Field/code}"
    draw = randomizer(groups, "FL_draw", SubSet=1, EvenPresentation=True)
    eligible["Flow"] = [draw]
    root["Flow"] = [draw, end] if at_entry else [intro, eligible, end]
    return data, groups


@pytest.mark.parametrize("at_entry", [True, False])
def test_group_assignment_keeps_fields_and_pages_together(tmp_path, at_entry):
    from edsl import ScenarioList

    data, _ = field_and_block_source(at_entry)
    report = import_qsf(data, allocation_scope="study")
    assert not report.diagnostics
    (plan,) = report.assignments
    assert [a["block_ids"] for a in plan["alternatives"]] == [["BL_1"], ["BL_2"]]
    assert [a["fields_flow_id"] for a in plan["alternatives"]] == [
        "FL_fields_0",
        "FL_fields_1",
    ]
    path = str(tmp_path / "survey.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    if at_entry:
        assert report.scenario_list_method == "balanced"
        rows_path = str(tmp_path / "rows.ep")
        report.scenario_list.save(rows_path, sync_coop=False)
        rows = ScenarioList.git.load(rows_path, sync_coop=False)
        assert [row[plan["arm_index_field"]] for row in rows] == ["0", "1"]
        results = (
            survey.by(rows)
            .by(Model("test", canned_response="ok"))
            .run(
                cache=False,
                disable_remote_inference=True,
                disable_remote_cache=True,
                progress_bar=False,
                stop_on_exceptions=True,
            )
        )
    else:
        assert plan["eligibility"] and report.scenario_list is None
        results = run(
            survey, [(str(i), "Woman" if i < 4 else "Man", None) for i in range(8)]
        )
    chosen = Counter()
    for row in results:
        sel = row.answer.get(plan["question"])
        code = row.answer["qsf_code"]
        assert row.answer["end"] == "ok"
        if not at_entry and row.answer["gender"] == "Man":
            assert code == "" and sel is None
            assert not any(row.answer.get(n) for n in ("control", "treatment"))
            continue
        chosen[sel] += 1
        alt = plan["alternatives"][int(sel)]
        assert code == alt["values"]["code"]
        for i, name in enumerate(("control", "treatment")):
            assert (row.answer.get(name) == "ok") == (i == int(sel))
        if at_entry:
            assert "Code 01" in row["prompt"][alt["questions"][0] + "_user_prompt"].text
    assert chosen == ({"0": 1, "1": 1} if at_entry else {"0": 2, "1": 2})
    if not at_entry:
        writes = [
            e
            for b in results.shared_state["bindings"]
            for e in b["events"]
            if e["kind"] == "write"
        ]
        assert len(writes) == 4


@pytest.mark.parametrize(
    "variant", ["late_field", "missing_block", "dynamic", "script", "overwrite"]
)
def test_unsupported_group_assignment_keeps_its_finding(variant):
    data, groups = field_and_block_source(True)
    if variant == "late_field":
        groups[0]["Flow"].reverse()
    elif variant == "missing_block":
        groups[0]["Flow"][1]["ID"] = "BL_missing"
    elif variant == "dynamic":
        groups[0]["Flow"][0]["EmbeddedData"][0]["Value"] = "$e{1 + 1}"
    elif variant == "script":
        control = next(
            e
            for e in data["SurveyElements"]
            if e.get("PrimaryAttribute") == "QIDcontrol"
        )
        control["Payload"]["QuestionJS"] = "changeStudyFields()"
    else:
        data["SurveyElements"][-1]["Payload"]["Flow"].append(
            deepcopy(groups[0]["Flow"][0])
        )
    report = import_qsf(data, allocation_scope="study")
    assert not report.assignments and report.scenario_list is None
    assert any(d.feature == "Randomizer" for d in report.diagnostics)


def nested_draw_source():
    data = instrument([["gender"], ["a"], ["b"], ["c"], ["d"], ["end"]])
    data["SurveyElements"][0]["Payload"].update(
        QuestionType="MC",
        Selector="SAVR",
        ChoiceOrder=["1", "2"],
        Choices={"1": {"Display": "Enter"}, "2": {"Display": "Bypass"}},
    )
    root = data["SurveyElements"][-1]["Payload"]
    intro, a, b, c, d, end = root["Flow"]
    shuffle = randomizer([a, b], "FL_shuffle", SubSet=2, EvenPresentation=True)
    inner = randomizer([c, d], "FL_inner", SubSet=1, EvenPresentation=True)
    root["Flow"] = [
        intro,
        branch(
            "QIDgender",
            1,
            [
                randomizer(
                    [shuffle, {"Type": "Group", "FlowID": "FL_group", "Flow": [inner]}],
                    "FL_outer",
                    SubSet=1,
                    EvenPresentation=True,
                )
            ],
            "FL_entry",
        ),
        end,
    ]
    return data


def test_nested_draws_only_allocate_in_the_reached_arm(tmp_path):
    report = import_qsf(nested_draw_source(), allocation_scope="nested")
    assert not report.diagnostics
    plans = {p["flow_id"]: p for p in report.assignments}
    assert set(plans) == {"FL_inner", "FL_outer", "FL_shuffle"}
    outer, inner = [plans[n]["question"] for n in ("FL_outer", "FL_inner")]
    assert [a["block_ids"] for a in plans["FL_outer"]["alternatives"]] == [
        ["BL_1", "BL_2"],
        ["BL_3", "BL_4"],
    ]
    path = str(tmp_path / "nested.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    profiles = [("early", "Bypass", "")] + [(f"r{i}", "Enter", "") for i in range(8)]
    results = run(survey, profiles)
    allocations = Counter()
    for row in results:
        assert row.answer["end"] == "ok"
        viewed = {n for n in ("a", "b", "c", "d") if row.answer.get(n) is not None}
        arm = row.answer.get(outer)
        sub = row.answer.get(inner)
        allocations[arm, sub] += 1
        if arm is None:
            assert row.answer["gender"] == "Bypass" and sub is None and not viewed
        elif arm == "0":
            assert viewed == {"a", "b"} and sub is None
        else:
            assert viewed == {["c", "d"][int(sub)]}
    assert allocations == {
        (None, None): 1,
        ("0", None): 4,
        ("1", "0"): 2,
        ("1", "1"): 2,
    }
    for flow_id, expected in [("FL_outer", 8), ("FL_inner", 4)]:
        binding = next(
            b
            for b in results.shared_state["bindings"]
            if b["state_id"] == plans[flow_id]["state_id"]
        )
        state = [e for e in binding["events"] if e["kind"] == "write"][-1]["state"][
            plans[flow_id]["machine"]
        ]
        assert (
            len(state["assignments"]) == expected
            and "early" not in state["assignments"]
        )

    resumed = run(Survey.git.load(path, sync_coop=False), profiles)
    assert [(r.answer.get(outer), r.answer.get(inner)) for r in resumed] == [
        (r.answer.get(outer), r.answer.get(inner)) for r in results
    ]
    assert all(
        event["status"] == "noop"
        for binding in resumed.shared_state["bindings"]
        for event in binding["events"]
        if event["kind"] == "write"
    )


def test_unsupported_inner_selection_is_reported():
    data = nested_draw_source()
    draw = data["SurveyElements"][-1]["Payload"]["Flow"][1]["Flow"][0]
    shuffle = draw["Flow"][0]
    shuffle["SubSet"] = 2
    shuffle["Flow"].append(deepcopy(shuffle["Flow"][0]))
    result = import_qsf(data, allocation_scope="nested")
    assert "FL_outer" not in [p["flow_id"] for p in result.assignments]
    assert any(
        d.source_id == "FL_outer" and d.feature == "Randomizer"
        for d in result.diagnostics
    )


def display_branch(marker, operator, block):
    gate = branch(marker, 1, [block], "FL_" + operator)
    gate["BranchLogic"]["0"]["0"].update(
        LeftOperand=f"q://{marker}/QuestionDisplayed",
        ChoiceLocator=f"q://{marker}/DisplayableQuestion/1",
        Operator=operator,
    )
    return gate


def display_source(even):
    data = instrument([["before", "marker"], ["other"], ["shown"], ["hidden"]])
    marker = data["SurveyElements"][1]["Payload"]
    marker.update(QuestionType="DB", Selector="TB")
    flow = data["SurveyElements"][-1]["Payload"]
    a, b, shown, hidden = flow["Flow"]
    flow["Flow"] = [
        randomizer([a, b], SubSet=1, EvenPresentation=even),
        display_branch("QIDmarker", "Displayed", shown),
        display_branch("QIDmarker", "NotDisplayed", hidden),
    ]
    return data


@pytest.mark.parametrize("even", [False, True])
def test_display_of_allocated_message_routes_without_a_source_answer(tmp_path, even):
    result = import_qsf(display_source(even), allocation_scope="display")
    assert {d.feature for d in result.diagnostics} == {"StimulusContext"}
    path = str(tmp_path / "arms.ep")
    result.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    (plan,) = result.assignments
    draw = plan["question"] if even else plan["draw"]
    for value, expected in zip(("0", "1") if even else (0.0, 0.5), ("shown", "hidden")):
        group = None
        route = []
        while True:
            page = survey.next_group(group, {draw: value})
            if page["is_end"]:
                break
            group = page["group_name"]
            route.extend(page["question_names"])
            assert len(route) <= len(survey.question_names)
        assert ("marker" in route) == (expected == "shown")
        assert [name for name in route if name in ("shown", "hidden")] == [expected]


@pytest.mark.parametrize(
    "variant",
    [
        "earlier_skip",
        "display_logic",
        "repeat",
        "loop",
        "choice",
        "script",
        "sample",
    ],
)
def test_assignment_alone_cannot_prove_ambiguous_exposure(variant):
    data = display_source(True)
    blocks = next(e["Payload"] for e in data["SurveyElements"] if e["Element"] == "BL")
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    test = flow[1]["BranchLogic"]["0"]["0"]
    if variant == "earlier_skip":
        blocks[0]["BlockElements"][0]["SkipLogic"] = [
            {"Condition": "Displayed", "SkipToDestination": "ENDOFBLOCK"}
        ]
    elif variant == "display_logic":
        data["SurveyElements"][1]["Payload"]["DisplayLogic"] = {"Type": "Unrecognized"}
    elif variant == "repeat":
        blocks[1]["BlockElements"].append(deepcopy(blocks[0]["BlockElements"][1]))
    elif variant == "loop":
        blocks[0].setdefault("Options", {})["Looping"] = "Static"
    elif variant == "script":
        data["SurveyElements"][0]["Payload"]["QuestionJS"] = "this.hideNextButton();"
    elif variant == "sample":
        from tests.surveys.test_qsf_native_randomization import set_options

        set_options(data, ["before", "marker"], 1)
    elif variant == "choice":
        test["ChoiceLocator"] = "q://QIDmarker/DisplayableChoice/1"
    result = import_qsf(data, allocation_scope="display")
    if variant == "repeat":
        assert_repeated_message_exposure(result)
        return
    if variant in ("earlier_skip", "sample", "display_logic"):
        # The allocation alone cannot prove exposure. An acknowledgement
        # after the actual skip or sample does, even after a reload.
        if variant == "display_logic":
            assert any(d.feature == "DisplayLogic" for d in result.diagnostics)
        assert not any(d.feature == "BranchLogic" for d in result.diagnostics)
        survey = Survey.from_dict(result.survey.to_dict())
        for value in (None, "continued"):
            for name in ("shown", "hidden"):
                skipped = survey.rule_collection.skip_question_before_running(
                    survey.question_names.index(name),
                    {} if value is None else {"marker.answer": value},
                )
                assert skipped == ((name == "shown") != (value == "continued"))
        return
    assert any(
        d.source_id == "FL_Displayed" and d.feature == "BranchLogic"
        for d in result.diagnostics
    )


def entry_recipient():
    return {
        "Type": "EmbeddedData",
        "FlowID": "FL_input",
        "EmbeddedData": [
            {"Type": "Recipient", "Field": "code", "VariableType": "String"}
        ],
    }


@pytest.mark.parametrize("at_entry", [True, False])
def test_entry_recipient_is_overwritten_only_at_the_authored_draw(at_entry, tmp_path):
    from edsl import ScenarioList

    data, _ = field_and_block_source(at_entry)
    root = data["SurveyElements"][-1]["Payload"]["Flow"]
    if not at_entry:
        intro, eligible, end = root
        root[:] = [intro, eligible["Flow"][0], end]
    root.insert(0 if at_entry else 1, entry_recipient())
    report = import_qsf(data, allocation_scope="study")
    (plan,) = report.assignments
    assert any(
        d.source_id == "FL_input" and d.feature == "EmbeddedData"
        for d in report.diagnostics
    )
    survey_path = str(tmp_path / "survey.ep")
    report.survey.save(survey_path, sync_coop=False)
    survey = Survey.git.load(survey_path, sync_coop=False)
    if at_entry:
        assert report.scenario_list_method == "balanced"
        path = str(tmp_path / "fields.ep")
        report.scenario_list.save(path, sync_coop=False)
        rows = ScenarioList.git.load(path, sync_coop=False)
        results = (
            survey.by(rows)
            .by(Model("test", canned_response="ok"))
            .run(
                disable_remote_cache=True,
                disable_remote_inference=True,
                cache=False,
                progress_bar=False,
            )
        )
    else:
        assert report.scenario_list is None
        assert survey.question_names.index(plan["question"]) > 0
        results = run(survey, [(str(i), "Woman", "Younger") for i in range(4)])
    for result in results:
        selected = int(result.answer[plan["question"]])
        assert (
            result.answer[plan["fields"]["code"]]
            == plan["alternatives"][selected]["values"]["code"]
        )
        assert (result.answer.get("control") == "ok") == (selected == 0)
        assert (result.answer.get("treatment") == "ok") == (selected == 1)


@pytest.mark.parametrize(
    "variant", ["guarded", "late_recipient", "extra_write", "scripted", "private"]
)
def test_recipient_overwrite_does_not_mask_other_sources(variant):
    data, _ = field_and_block_source(variant != "guarded")
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    incoming = entry_recipient()
    flow.insert(0, incoming)
    if variant == "late_recipient":
        flow.insert(-1, {**incoming, "FlowID": "FL_late"})
    elif variant == "extra_write":
        flow.insert(
            -1,
            {
                **incoming,
                "FlowID": "FL_late",
                "EmbeddedData": [{"Type": "Custom", "Field": "code", "Value": "later"}],
            },
        )
    elif variant == "scripted":
        next(
            e["Payload"]
            for e in data["SurveyElements"]
            if e.get("PrimaryAttribute") == "QIDcontrol"
        )["QuestionJS"] = "custom"
    elif variant == "private":
        incoming["EmbeddedData"][0]["DataVisibility"] = {"Private": True}
    report = import_qsf(data, allocation_scope="study")
    assert report.scenario_list is None
    assert not any(plan.get("flow_id") == "FL_draw" for plan in report.assignments)


@pytest.mark.parametrize("ending", ["plain", "library", "explicit_default"])
def test_screenout_stops_before_balanced_draw(tmp_path, ending):
    data = source()
    root = data["SurveyElements"][-1]["Payload"]
    end = {"Type": "EndSurvey", "FlowID": "FL_screened_out"}
    if ending == "explicit_default":
        end.update(
            EndingType="Advanced",
            Options={"Advanced": "true", "SurveyTermination": "DefaultMessage", "EOSRedirectURL": ""},
        )
    if ending == "library":
        end.update(
            EndingType="Advanced",
            Options={
                "SurveyTermination": "DisplayMessage",
                "EOSMessage": "MS_excluded",
            },
        )
    root["Flow"].insert(1, branch("QIDgender", 2, [end], "FL_screen"))
    report = import_qsf(data, allocation_scope="screening")
    (exit_step,) = report.flow_endings
    assert exit_step["flow_id"] == end["FlowID"]
    assert bool([d for d in report.diagnostics if d.feature == "EndSurvey"]) == (ending == "library")
    path = str(tmp_path / "screening.ep")
    report.survey.save(path)
    survey = Survey.load(path)
    results = run(survey, [("no", "Man", ""), ("yes", "Woman", "")])
    denied, allowed = results
    assert denied.answer[exit_step["question"]] == "end"
    assert not any(denied.answer.get(p["question"]) for p in report.assignments)
    assert not denied.answer.get("end")
    assert allowed.answer.get(exit_step["question"]) is None
    assert allowed.answer["end"] == "ok"
    assert any(allowed.answer.get(p["question"]) for p in report.assignments)


@pytest.mark.parametrize(
    "extra", [
        {"DoNotRecord": "true"}, {"SurveyTermination": "Redirect"},
        {"SurveyTermination": "DefaultMessage", "ResponseFlag": "ScreenedOut"},
        {"SurveyTermination": "DefaultMessage", "CountQuotas": "No"},
    ]
)
def test_unsupported_response_dispositions_stay_in_review(extra):
    data = source()
    end = {"Type": "EndSurvey", "EndingType": "Advanced", "Options": extra}
    data["SurveyElements"][-1]["Payload"]["Flow"].insert(
        1, branch("QIDgender", 2, [end], "FL_screen")
    )
    if "CountQuotas" in extra:
        data["SurveyElements"].append({"Element": "QO", "PrimaryAttribute": "QO_one", "Payload": {}})
    report = import_qsf(data, allocation_scope="screening")
    assert not report.flow_endings
    assert any(d.feature == "EndSurvey" for d in report.diagnostics)


@pytest.mark.parametrize("as_message", [False, True])
def test_balanced_draw_filters_branch_alternatives_before_allocating(
    tmp_path, as_message
):
    data = source()
    root = data["SurveyElements"][-1]["Payload"]
    intro, first, *_, end = root["Flow"]
    draw = first["Flow"][0]
    gates = [
        branch("QIDgender", 1, [block], f"FL_gate_{i}")
        for i, block in enumerate(draw["Flow"])
    ]
    if as_message:
        raw = next(
            e["Payload"]
            for e in data["SurveyElements"]
            if e["Element"] == "SQ" and e["PrimaryAttribute"] == "QIDgender"
        )
        raw.update(QuestionType="DB", Selector="TB")
        for gate in gates:
            gate["BranchLogic"]["0"]["0"].update(
                Operator="Displayed",
                ChoiceLocator="q://QIDgender/DisplayableQuestion/1",
                LeftOperand="q://QIDgender/QuestionDisplayed",
            )
    draw["Flow"] = gates
    root["Flow"] = [intro, draw, end]
    report = import_qsf(data, allocation_scope="eligible")
    (allocation,) = report.assignments
    assert allocation["eligibility"]
    saved = str(tmp_path / "eligible.ep")
    report.survey.save(saved)
    survey = Survey.load(saved)
    results = run(survey, [(str(i), "Woman" if i % 2 else "Man", "") for i in range(6)])
    seen = Counter()
    for row in results:
        eligible = as_message or row.agent.traits["scripted_gender"] == "Woman"
        arm = row.answer.get(allocation["question"])
        assert (arm is not None) == eligible
        if eligible:
            seen[arm] += 1
        for index, name in enumerate(("control", "treatment")):
            assert (row.answer.get(name) == "ok") == (arm == str(index))
    assert max(seen.values()) - min(seen.values()) <= 1
    assert len(seen) == 2


def eligible_source():
    data = source()
    root = data["SurveyElements"][-1]["Payload"]
    intro, first, *_, end = root["Flow"]
    draw = first["Flow"][0]
    draw["Flow"] = [
        branch("QIDgender", i, [block], f"FL_gate_{i}")
        for i, block in enumerate(draw["Flow"], 1)
    ]
    root["Flow"] = [intro, draw, end]
    return data


def test_distinct_branch_predicates_generate_eligible_pool_and_skip_empty_draw(
    tmp_path,
):
    data = eligible_source()
    draw = data["SurveyElements"][-1]["Payload"]["Flow"][1]
    report = import_qsf(data, allocation_scope="eligible")
    (plan,) = report.assignments
    assert not report.diagnostics
    saved = tmp_path / "conditional.ep"
    report.survey.git.save(saved)
    survey = Survey.git.load(saved, sync_coop=False)
    results = run(
        survey, [("w", "Woman", ""), ("m", "Man", ""), ("n", "Nonbinary", "")]
    )
    for row in results:
        selected = {"w": "0", "m": "1", "n": None}[row.agent.traits["respondent_id"]]
        assert row.answer[plan["eligible_question"]] == (
            [] if selected is None else [selected]
        )
        assert row.answer.get(plan["question"]) == selected
        assert (row.answer.get("control") == "ok") == (selected == "0")
        assert (row.answer.get("treatment") == "ok") == (selected == "1")
        assert row.answer["end"] == "ok"
    draw["Flow"][0]["BranchLogic"]["0"]["0"]["Operator"] = "Unknown"
    review = import_qsf(data, allocation_scope="eligible")
    assert not review.assignments
    assert any(d.feature == "Randomizer" for d in review.diagnostics)


def test_trailing_writes_follow_arm_pages_and_forward_the_incoming_value(tmp_path):
    from edsl import Scenario

    data, groups = field_and_block_source(False)
    for group in groups:
        group["Flow"].reverse()
    groups[1]["Flow"].append(
        {
            "Type": "EmbeddedData",
            "FlowID": "FL_extra",
            "EmbeddedData": [{"Field": "extra code", "Value": "only here"}],
        }
    )
    end = next(
        e["Payload"]
        for e in data["SurveyElements"]
        if e.get("PrimaryAttribute") == "QIDend"
    )
    end["QuestionText"] = "Final ${e://Field/code} / ${e://Field/extra code}"
    report = import_qsf(data, allocation_scope="tail_test")
    assert not report.diagnostics
    plan = next(a for a in report.assignments if a.get("fields_after_blocks"))
    readers = next(
        a["fields"]
        for a in report.assignments
        if a["kind"] == "recipient_scenario_input"
    )
    assert plan["alternatives"][1]["fields_flow_ids"] == ["FL_fields_1", "FL_extra"]
    path = str(tmp_path / "post_block.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    order = survey.question_names
    for name in ("control", "treatment"):
        assert (
            order.index(readers["code"])
            < order.index(name)
            < order.index(plan["fields"]["code"])
        )
        assert readers["code"] + ".answer" in survey[name].question_text
    assert order.index(plan["fields"]["code"]) < order.index("end")
    assert plan["fields"]["code"] + ".answer" in survey["end"].question_text
    rows = run(
        survey.by(Scenario({"code": "incoming", "extra code": "prior"})),
        [(str(i), "Woman" if i < 4 else "Man", None) for i in range(6)],
    )
    visited = Counter()
    for row in rows:
        arm = row.answer.get(plan["question"])
        visited[arm] += 1
        expected_code = {"0": "01", "1": "02", None: "incoming"}[arm]
        expected_extra = "only here" if arm == "1" else "prior"
        assert row.answer[readers["code"]] == "incoming"
        assert row.answer[plan["fields"]["code"]] == expected_code
        assert row.answer[plan["fields"]["extra code"]] == expected_extra
        assert bool(row.answer.get("control")) == (arm == "0")
        assert bool(row.answer.get("treatment")) == (arm == "1")
    assert visited == {"0": 2, "1": 2, None: 2}
    writes = [
        e
        for b in rows.shared_state["bindings"]
        for e in b["events"]
        if e["kind"] == "write"
    ]
    assert len(writes) == 4


@pytest.mark.parametrize("case", ["flow_only", "dynamic", "outside_writer", "ambiguous_case"])
def test_unsupported_trailing_write_does_not_install_a_partial_allocator(case):
    data, groups = field_and_block_source(False)
    for group in groups:
        group["Flow"].reverse()
    field = groups[0]["Flow"][-1]["EmbeddedData"][0]
    if case == "flow_only":
        field["FlowOnly"] = True
    elif case == "dynamic":
        field["Value"] = "${e://Field/other}"
    elif case == "outside_writer":
        data["SurveyElements"][-1]["Payload"]["Flow"].append(
            deepcopy(groups[0]["Flow"][-1])
        )
    else:
        field["Field"] = "Code"
    report = import_qsf(data, allocation_scope="study")
    assert not report.assignments
    assert any(d.feature == "Randomizer" for d in report.diagnostics)


def test_arm_pages_only_capture_fields_they_read_before_a_full_write():
    data, groups = field_and_block_source(True)
    for group in groups:
        group["Flow"].reverse()
        group["Flow"][-1]["EmbeddedData"].append({"Field": "finished", "Value": "yes"})
    report = import_qsf(data, allocation_scope="study")
    assert not report.diagnostics
    (incoming,) = [
        a["fields"]
        for a in report.assignments
        if a.get("kind") == "recipient_scenario_input"
    ]
    assert set(incoming) == {"code"}
    (write,) = [a for a in report.assignments if a.get("fields_after_blocks")]
    assert set(write["fields"]) == {"code", "finished"}
    assert report.scenario_list is None


@pytest.mark.parametrize("trailing", [False, True])
def test_filtered_allocation_pairs_pages_and_field_writes(tmp_path, trailing):
    data, groups = field_and_block_source(False)
    root = data["SurveyElements"][-1]["Payload"]["Flow"]
    intro, outer, end = root
    draw = outer["Flow"][0]
    gates = []
    for i, group in enumerate(groups):
        steps = group["Flow"]
        if trailing:
            steps.reverse()
        gates.append(branch("QIDgender", 1, steps, f"FL_option_{i}"))
    # The first alternative admits either response, the second only "Woman".
    also = branch("QIDgender", 2, [], "unused")["BranchLogic"]["0"]
    gates[0]["BranchLogic"]["1"] = dict(also, Type="ElseIf")
    draw["Flow"] = gates
    root[:] = [intro, draw, end]
    report = import_qsf(data, allocation_scope="study")
    plan = next(p for p in report.assignments if p.get("eligible_question"))
    saved = tmp_path / "two-pools.ep"
    report.survey.git.save(saved)
    survey = Survey.git.load(saved, sync_coop=False)
    profiles = [
        (str(i), "Woman" if i < 4 else "Man" if i == 4 else "Nonbinary", "")
        for i in range(6)
    ]
    rows = run(survey, profiles)
    observed = set()
    for row in rows:
        pool = row.answer[plan["eligible_question"]]
        expected = {"Woman": ["0", "1"], "Man": ["0"], "Nonbinary": []}[
            row.answer["gender"]
        ]
        assert pool == expected
        selected = row.answer.get(plan["question"])
        if pool:
            assert selected in pool
            observed.add(selected)
            assert row.answer[plan["fields"]["code"]] == (
                "01" if selected == "0" else "02"
            )
        else:
            assert selected is None
        for i, name in enumerate(("control", "treatment")):
            assert (row.answer.get(name) == "ok") == (selected == str(i))
    assert observed == {"0", "1"}


def test_choice_display_requires_an_authored_visible_option():
    data = source()
    intro, first, *_, end = data["SurveyElements"][-1]["Payload"]["Flow"]
    draw = first["Flow"][0]
    shown = branch("QIDgender", 1, [draw["Flow"][0]], "FL_visible")
    test = shown["BranchLogic"]["0"]["0"]
    test.update(Operator="Displayed", LeftOperand="q://QIDgender/ChoiceDisplayed/1")
    selected = branch("QIDgender", 1, [draw["Flow"][1]], "FL_selected")
    draw["Flow"] = [shown, selected]
    data["SurveyElements"][-1]["Payload"]["Flow"] = [intro, draw, end]
    report = import_qsf(data, allocation_scope="study")
    assert report.assignments[0]["eligible_question"]
    q = next(
        e["Payload"]
        for e in data["SurveyElements"]
        if e.get("PrimaryAttribute") == "QIDgender"
    )
    q["Choices"]["1"]["DisplayLogic"] = {"Type": "BooleanExpression"}
    report = import_qsf(data, allocation_scope="study")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)


def exposure_route(survey, answers, **order):
    group, route = None, []
    while True:
        page = survey.next_group(group, answers, **order)
        if page["is_end"]:
            return route
        group = page["group_name"]
        route.extend(page["question_names"])
        assert len(route) <= len(survey.question_names)


@pytest.mark.parametrize("even", [False, True])
def test_skipped_inner_draw_does_not_imply_exposure(even):
    data = display_source(even)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[0] = randomizer(
        [flow[0], deepcopy(flow[0]["Flow"][1])],
        "FL_outer",
        SubSet=1,
        EvenPresentation=True,
    )
    result = import_qsf(data, allocation_scope="display")
    assert not any(d.feature == "BranchLogic" for d in result.diagnostics)
    plans = {p["flow_id"]: p for p in result.assignments}
    outer = plans["FL_outer"]["question"]
    inner = plans["FL_order"]["question" if even else "draw"]
    survey = Survey.from_dict(result.survey.to_dict())
    for answers, visible in [
        ({outer: "1"}, False),
        ({outer: "0", inner: "0" if even else 0.0}, True),
        ({outer: "0", inner: "1" if even else 0.5}, False),
    ]:
        route = exposure_route(survey, answers)
        assert ("marker" in route) == visible
        assert ("shown" in route) == visible
        assert ("hidden" in route) != visible


@pytest.mark.parametrize("even", [False, True])
@pytest.mark.parametrize("control", ["text", "converted_text", "slider", "choice", "shuffled_choice", "shuffled_options"])
def test_displayed_control_is_independent_of_its_answer(tmp_path, even, control):
    data = display_source(even)
    marker = data["SurveyElements"][1]["Payload"]
    if control in ("text", "converted_text"):
        marker.update(QuestionType="TE", Selector="ESTB")
        if control == "converted_text":
            marker.update(
                Choices={"4": {"Display": "Old option"}, "5": {"Display": "Unused"}},
                ChoiceOrder=["4", "5"],
            )
        locator, operand = "ChoiceTextEntryValue", "ChoiceDisplayed"
    elif control == "slider":
        marker.update(
            QuestionType="Slider", Selector="HSLIDER",
            Choices={"9": {"Display": "rating"}}, ChoiceOrder=["9"],
            Configuration={"CSSliderMin": 0, "CSSliderMax": 100, "NumDecimals": 1},
        )
        locator, operand = "ChoiceNumericEntryValue/9", "ChoiceDisplayed/9"
    else:
        marker.update(
            QuestionType="MC", Selector="SAVR",
            Choices={"9": {"Display": "Yes"}, "7": {"Display": "No"}},
            ChoiceOrder=["9", "7"],
        )
        locator, operand = "SelectableChoice/9", "ChoiceDisplayed/9"
        if control == "shuffled_options":
            marker["Randomization"] = {"Type": "All", "TotalRandSubset": "", "Advanced": None}
        if control == "shuffled_choice":
            from tests.surveys.test_qsf_native_randomization import set_options

            set_options(data, ["before", "marker"])
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    for node in flow[1:]:
        node["BranchLogic"]["0"]["0"].update(
            ChoiceLocator="q://QIDmarker/" + locator,
            LeftOperand="q://QIDmarker/" + operand,
        )
    result = import_qsf(data, allocation_scope="display")
    assert not any(d.feature in ("BranchLogic", "RandomizeQuestions") for d in result.diagnostics)
    path = str(tmp_path / "control.ep")
    result.survey.save(path)
    survey = Survey.load(path)
    plan = next(p for p in result.assignments if p["flow_id"] == "FL_order")
    draw = plan["question" if even else "draw"]
    for selected, value in enumerate(("0", "1") if even else (0.0, 0.5)):
        for seed in range(4):
            order = survey.draw_question_plan(order_seed=seed)["order"]
            route = exposure_route(survey, {draw: value}, order=order)
            assert ("marker" in route) == (selected == 0)
            assert ("shown" in route) == (selected == 0)
            assert ("hidden" in route) == (selected == 1)
    flow[1]["BranchLogic"]["0"]["0"]["LeftOperand"] += "/unknown"
    result = import_qsf(data, allocation_scope="display")
    assert any(d.source_id == "FL_Displayed" and d.feature == "BranchLogic"
               for d in result.diagnostics)


def test_text_exposure_does_not_assume_behavioral_choices_are_inactive():
    data = display_source(False)
    marker = data["SurveyElements"][1]["Payload"]
    marker.update(
        QuestionType="TE", Selector="ESTB", ChoiceOrder=["1"],
        Choices={"1": {"Display": "Other", "TextEntry": "true"}},
    )
    test = data["SurveyElements"][-1]["Payload"]["Flow"][1]["BranchLogic"]["0"]["0"]
    test.update(ChoiceLocator="q://QIDmarker/ChoiceTextEntryValue", LeftOperand="q://QIDmarker/ChoiceDisplayed")
    result = import_qsf(data)
    assert any(d.source_id == "FL_Displayed" and d.feature == "BranchLogic" for d in result.diagnostics)


def assert_repeated_message_exposure(report):
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    saved = Survey.from_dict(report.survey.to_dict())
    copies = [row["edsl_names"][0] for row in report.questions if row["qid"] == "QIDmarker"]
    assert len(set(copies)) == 2
    for seen in ([], copies[:1], copies[1:], copies):
        answers = {name + ".answer": "continued" for name in seen}
        for name in ("shown", "hidden"):
            skipped = saved.rule_collection.skip_question_before_running(
                saved.question_names.index(name), answers
            )
            assert skipped == ((name == "shown") != bool(seen))


def test_later_reuse_does_not_erase_earlier_exposure():
    data = display_source(True)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    repeated = deepcopy(flow[0]["Flow"][0])
    repeated["FlowID"] = "FL_repeat"
    flow.append(repeated)
    report = import_qsf(data, allocation_scope="display")
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    draw = next(p["question"] for p in report.assignments if p["flow_id"] == "FL_order")
    saved = Survey.from_dict(report.survey.to_dict())
    for answer, expected in [("0", "shown"), ("1", "hidden")]:
        route = exposure_route(saved, {draw: answer})
        assert [n for n in route if n in ("shown", "hidden")] == [expected]
    flow.insert(1, flow.pop())
    report = import_qsf(data, allocation_scope="display")
    assert_repeated_message_exposure(report)


@pytest.mark.parametrize("trailing", [False, True])
def test_control_with_no_write_keeps_incoming_value_and_draw_identity(tmp_path, trailing):
    from edsl import Scenario

    data, groups = field_and_block_source(False)
    if trailing:
        groups[0]["Flow"].reverse()
    groups[1] = groups[1]["Flow"][1]
    report = import_qsf(data, allocation_scope="sparse_block")
    assert not report.diagnostics
    (plan,) = [p for p in report.assignments if p["kind"] == "balanced_allocation"]
    assert plan["fields_after_blocks"] is trailing
    assert plan["alternatives"][1]["values"] == {}
    assert plan["alternatives"][1]["fields_flow_ids"] == []
    assert plan["alternatives"][1]["block_id"] == "BL_2"
    path = str(tmp_path / "sparse.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    name = plan["fields"]["code"]
    for arm in ("control", "treatment"):
        assert (survey.question_names.index(name) > survey.question_names.index(arm)) == trailing
        assert (name + ".answer" in survey[arm].question_text) != trailing
    profiles = [(str(i), "Woman" if i < 4 else "Man", None) for i in range(6)]
    result = run(survey.by(Scenario({"code": "prior"})), profiles)
    assert Counter(r.answer.get(plan["question"]) for r in result) == {"0": 2, "1": 2, None: 2}
    for row in result:
        selected = row.answer.get(plan["question"])
        assert row.answer[name] == ("01" if selected == "0" else "prior")
        assert (row.answer.get("control") == "ok") == (selected == "0")
        assert (row.answer.get("treatment") == "ok") == (selected == "1")


def test_balanced_field_only_groups_bind_encoded_prompt_after_reload(tmp_path):
    data, groups = field_and_block_source(False)
    for group in groups:
        group["Flow"].pop()
        group["Flow"][0]["EmbeddedData"][0]["Field"] = "Person A"
    end = next(e["Payload"] for e in data["SurveyElements"] if e.get("PrimaryAttribute") == "QIDend")
    end["QuestionText"] = "Read about ${e://Field/Person%20A}"
    report = import_qsf(data, allocation_scope="group_only")
    assert not report.diagnostics
    (plan,) = [p for p in report.assignments if p["kind"] == "balanced_allocation"]
    assert all(a["questions"] == [] for a in plan["alternatives"])
    path = str(tmp_path / "groups.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    result = run(survey, [(str(i), "Woman", None) for i in range(4)])
    label = plan["fields"]["Person A"]
    assert Counter(row.answer[label] for row in result) == {"01": 2, "02": 2}
    for row in result:
        text = survey["end"].render({label: {"answer": row.answer[label]}})
        assert text.question_text == "Read about " + row.answer[label]


@pytest.mark.parametrize("bad", ["missing", "flow_only", "dynamic", "extra", "opaque"])
def test_sparse_control_does_not_hide_an_unsupported_write(bad):
    data, groups = field_and_block_source(False)
    groups[1] = groups[1]["Flow"][1]
    step = groups[0]["Flow"][0]
    if bad == "missing":
        groups[1]["ID"] = "BL_missing"
    elif bad == "flow_only":
        step["EmbeddedData"][0]["FlowOnly"] = True
    elif bad == "dynamic":
        step["EmbeddedData"][0]["Value"] = "${e://Field/from_elsewhere}"
    elif bad == "extra":
        groups[0]["Flow"].append(deepcopy(step))
    else:
        groups[0]["BranchLogic"] = {"Type": "BooleanExpression"}
    report = import_qsf(data, allocation_scope="sparse_reject")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not report.survey._state_before_writes


@pytest.mark.parametrize("even", [True, False])
def test_skipped_pick_one_draw_preserves_initial_field_after_reload(tmp_path, even):
    from tests.surveys.test_qsf_piped_writes import write

    data = source()
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    gate = flow[1]
    gate["Flow"] = [randomizer(
        [write("a", code="01"), write("b", code="02")],
        "FL_pick", SubSet=1, EvenPresentation=even,
    )]
    flow[:] = [write("initial", code="00", label="unchanged"), flow[0], gate, flow[-1]]
    elements[3]["Payload"]["QuestionText"] = "After ${e://Field/code}"
    report = import_qsf(data, allocation_scope=str(tmp_path))
    assert not any(d.feature in {"Randomizer", "BranchLogic", "PipedText"} for d in report.diagnostics)
    initial, pick = [a for a in report.assignments if "code" in a.get("fields", {})]
    assert initial["fields"]["code"] != pick["fields"]["code"]
    survey = Survey.from_dict(report.survey.to_dict())
    results = run(survey, [("a", "Woman", ""), ("b", "Man", "")])
    for result in results:
        taken = result.answer["gender"] == "Woman"
        value = result.answer[pick["fields"]["code"]]
        assert value in ({"01", "02"} if taken else {"00"})
        assert result.answer[initial["fields"]["code"]] == "00"
        rendered = survey["end"].render({
            name: {"answer": result.answer[name]}
            for name in (initial["fields"]["code"], pick["fields"]["code"])
        })
        assert rendered.question_text == f"After {value}"


@pytest.mark.parametrize("trailing", [False, True])
def test_ordered_arm_draws_forward_only_the_reached_stratum(tmp_path, trailing):
    from edsl import Scenario

    data, groups = field_and_block_source(False)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if trailing:
        for group in groups:
            group["Flow"].reverse()
    second = deepcopy(flow[1]["Flow"][0])
    second["FlowID"] = "FL_second"
    for i, arm in enumerate(second["Flow"]):
        arm["FlowID"] += "_second"
        for step in arm["Flow"]:
            step["FlowID"] += "_second"
            if step["Type"] == "EmbeddedData":
                step["EmbeddedData"][0]["Value"] = f"B{i}"
    flow.insert(2, branch("QIDgender", 2, [second], "FL_other"))
    end = next(e["Payload"] for e in data["SurveyElements"]
               if e.get("PrimaryAttribute") == "QIDend")
    end["QuestionText"] = "Final ${e://Field/code}"
    report = import_qsf(data, allocation_scope="repeated_pages")
    assert not report.diagnostics
    first, last = [a for a in report.assignments if a.get("kind") == "balanced_allocation"]
    assert first["fields"]["code"] != last["fields"]["code"]
    path = str(tmp_path / "ordered_draws.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    assert last["fields"]["code"] + ".answer" in survey["end"].question_text
    profiles = [(str(i), gender, None) for i, gender in enumerate(
        ["Woman", "Woman", "Man", "Man", "Nonbinary"]
    )]
    rows = run(survey.by(Scenario({"code": "incoming"})), profiles)
    totals = Counter()
    for row in rows:
        a = row.answer.get(first["question"])
        b = row.answer.get(last["question"])
        assert (a is not None) == (row.answer["gender"] == "Woman")
        assert (b is not None) == (row.answer["gender"] == "Man")
        expected = {"0": "01", "1": "02", None: "incoming"}[a]
        assert row.answer[first["fields"]["code"]] == expected
        assert row.answer[last["fields"]["code"]] == (expected if b is None else "B" + b)
        totals[a, b] += 1
    assert totals == {("0", None): 1, ("1", None): 1, (None, "0"): 1,
                      (None, "1"): 1, (None, None): 1}


@pytest.mark.parametrize("value", [True, "False", "unknown"])
def test_literal_display_expression_is_checked_like_a_branch(value):
    data = source()
    end = next(e["Payload"] for e in data["SurveyElements"]
               if e.get("PrimaryAttribute") == "QIDend")
    end["DisplayLogic"] = {
        "Type": "BooleanExpression", "inPage": False,
        "0": {"Type": "If", "0": {"Type": "Expression", "LogicType": "BooleanValue",
                                   "Value": value}},
    }
    report = import_qsf(data, allocation_scope="literal_display")
    if value == "unknown":
        assert any(d.feature == "DisplayLogic" for d in report.diagnostics)
        return
    assert not report.diagnostics
    row, = run(Survey.from_dict(report.survey.to_dict()), [("r", "Woman", None)])
    assert bool(row.answer.get("end")) == (value is True)


@pytest.mark.parametrize("policy", [
    {"Type": "SubSet", "TotalRandSubset": "1"},
    {"Type": "All", "Advanced": {"Undisplayed": ["9"]}},
])
def test_choice_visibility_cannot_be_inferred_from_subset(policy):
    data = display_source(False)
    marker = data["SurveyElements"][1]["Payload"]
    marker.update(QuestionType="MC", Selector="SAVR",
                  Choices={"9": {"Display": "Yes"}, "7": {"Display": "No"}},
                  ChoiceOrder=["9", "7"], Randomization=policy)
    for node in data["SurveyElements"][-1]["Payload"]["Flow"][1:]:
        node["BranchLogic"]["0"]["0"].update(
            ChoiceLocator="q://QIDmarker/SelectableChoice/9",
            LeftOperand="q://QIDmarker/ChoiceDisplayed/9",
        )
    result = import_qsf(data, allocation_scope="visibility")
    assert any(d.feature == "BranchLogic" for d in result.diagnostics)


@pytest.mark.parametrize("selector", ["SAVR", "MAVR"])
def test_visible_static_choice_alongside_a_write_in_can_admit_a_draw(selector):
    data = source()
    intro, first, *_, end = root = data["SurveyElements"][-1]["Payload"]["Flow"]
    draw = first["Flow"][0]
    q = data["SurveyElements"][0]["Payload"]
    q.update(Selector=selector)
    q["Choices"]["4"].update(TextEntry="true", Display="Other")
    def shown(i, child):
        arm = branch("QIDgender", 1, [child], f"FL_shown_{i}")
        arm["BranchLogic"]["0"]["0"].update(Operator="Displayed", LeftOperand="q://QIDgender/ChoiceDisplayed/1")
        return arm
    draw["Flow"] = [shown(i, child) for i, child in enumerate(draw["Flow"])]
    root[:] = [intro, draw, end]
    report = import_qsf(data, allocation_scope="study")
    assert report.survey["gender"].question_type.endswith("_with_other")
    assert any(a.get("kind") == "balanced_allocation" for a in report.assignments)
    q["Choices"]["1"]["DisplayLogic"] = {"Type": "BooleanExpression"}
    result = import_qsf(data, allocation_scope="study")
    assert any(d.feature == "Randomizer" for d in result.diagnostics)


def stratified_tree_source():
    data, _ = field_and_block_source(False)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    for element in data["SurveyElements"]:
        if element.get("PrimaryAttribute") in ("QIDcontrol", "QIDtreatment"):
            element["Payload"]["QuestionText"] = "Stimulus"
        if element.get("PrimaryAttribute") == "QIDend":
            element["Payload"]["QuestionText"] = "Final ${e://Field/code} / ${e://Field/extra}"

    def tree(prefix):
        tiers = []
        for tier in range(2):
            draw = deepcopy(flow[1]["Flow"][0])
            draw["FlowID"] = f"FL_{prefix}_{tier}"
            for index, group in enumerate(draw["Flow"]):
                label = f"{prefix}{tier}{index}"
                group["FlowID"] = "FL_group_" + label
                group["Flow"].reverse()
                page, write = group["Flow"]
                page["FlowID"] = "FL_page_" + label
                write["FlowID"] = "FL_write_" + label
                write["EmbeddedData"] = [{"Field": "code", "Value": label}]
                if index:
                    write["EmbeddedData"].append({"Field": "extra", "Value": label})
            tiers.append(draw)
        return randomizer(tiers, f"FL_{prefix}", SubSet=1, EvenPresentation=True)

    flow[1:2] = [
        branch("QIDgender", 1, [tree("A")], "FL_first"),
        branch("QIDgender", 2, [tree("B")], "FL_second"),
    ]
    return data


def test_stratified_tree_keeps_sparse_values_and_skips_inactive_allocators(tmp_path):
    data = stratified_tree_source()
    report = import_qsf(data, allocation_scope="tiers")
    assert not report.diagnostics
    plans = {a["flow_id"]: a for a in report.assignments if a.get("kind") == "balanced_allocation"}
    assert len(plans) == 6
    path = str(tmp_path / "trees.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    profiles = [(str(i), gender, None) for i, gender in enumerate(
        ["Woman", "Man"] * 4 + ["Nonbinary"]
    )]
    final = plans["FL_B_1"]["fields"]
    observed = Counter()
    for row in run(survey, profiles):
        prefix = {"Woman": "A", "Man": "B"}.get(row.answer["gender"])
        active = {key: row.answer[plan["question"]] for key, plan in plans.items()
                  if row.answer.get(plan["question"]) is not None}
        expected = ""
        if prefix:
            tier = active[f"FL_{prefix}"]
            index = active[f"FL_{prefix}_{tier}"]
            expected = prefix + tier + index
        assert len(active) == (2 if prefix else 0)
        assert row.answer[final["code"]] == expected
        assert row.answer[final["extra"]] == (expected if expected.endswith("1") else "")
        observed[expected] += 1
    assert observed == Counter([""] + [f"{p}{t}{i}" for p in "AB" for t in range(2) for i in range(2)])


def test_stratified_tree_checks_sparse_references_outside_first_arm():
    data = stratified_tree_source()
    page = next(e["Payload"] for e in data["SurveyElements"] if e.get("PrimaryAttribute") == "QIDcontrol")
    page["QuestionText"] = "Before the write ${e://Field/extra}"
    report = import_qsf(data, allocation_scope="tiers")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not any(plan.get("fields_after_blocks") for plan in report.assignments)
