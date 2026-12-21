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


def _repeated_message(operator):
    from tests.surveys.test_qsf_native_randomization import instrument, randomizer

    data = instrument(groups=[("notice",), ("other",), ("follow",), ("finish",)])
    elements = data["SurveyElements"]
    elements[0]["Payload"].update(QuestionType="DB", Selector="TB")
    flow = elements[-1]["Payload"]["Flow"]
    first, other, follow, finish = flow
    again = dict(first, FlowID="FL_repeat")
    flow[:] = [
        randomizer([first, other, again], SubSet=1),
        {
            "Type": "Branch", "FlowID": "FL_seen",
            "BranchLogic": {
                "Type": "BooleanExpression",
                "0": {"Type": "If", "0": displayed("QIDnotice", operator)},
            },
            "Flow": [follow],
        },
        finish,
    ]
    return data


@pytest.mark.parametrize("operator", ["Displayed", "NotDisplayed"])
def test_message_display_checks_the_visit_selected_by_a_draw(operator):
    report = import_qsf(_repeated_message(operator))
    assert {d.feature for d in report.diagnostics} == {"StimulusContext"}
    survey = Survey.from_dict(report.survey.to_dict())
    (draw,) = report.assignments
    names = [r["edsl_names"][0] for r in report.questions if r["qid"] == "QIDnotice"]
    assert len(set(names)) == 2
    for value, source in [(0.1, names[0]), (0.5, "other"), (0.9, names[1])]:
        session = survey.start_session()
        session.answer(draw["draw"], value)
        session.forward()
        assert session.current_name == source
        seen = source != "other"
        session.answer(source, "continued" if seen else "ok")
        session.forward()
        assert session.current_name == ("follow" if seen == (operator == "Displayed") else "finish")


def test_an_unvisited_later_copy_cannot_supply_a_message_answer():
    data = _repeated_message("Displayed")
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.append(dict(flow[0]["Flow"][0], FlowID="FL_later"))
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def absent_choice_source(placement):
    data, group = _inactive_gate()
    elements = data["SurveyElements"]
    locator = "q://QID1/SelectableChoice/2"
    group["0"] = dict(
        displayed("QID1", "Selected"), LeftOperand=locator, ChoiceLocator=locator,
    )
    if placement == "display":
        gate = elements[3]["Payload"]["Flow"].pop(1)
        elements[0]["Payload"]["DisplayLogic"] = gate["BranchLogic"]
    return data, group


@pytest.mark.parametrize("placement", ["branch", "display"])
@pytest.mark.parametrize("alternative", [False, True])
def test_absent_choice_is_false_and_preserves_live_disjunct(placement, alternative):
    data, group = absent_choice_source(placement)
    if alternative:
        live = "q://QID1/SelectableChoice/7"
        group["1"] = dict(group["0"], Conjuction="Or", ChoiceLocator=live, LeftOperand=live)
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    assert not report.diagnostics and not report.inactive_branch_sources
    target = {"flow_id": "FL_gate"} if placement == "branch" else {
        "flow_id": "FL_next", "display_qid": "QID2",
    }
    assert report.inactive_choices == [dict(qid="QID1", choice_id="2", **target)]
    survey = Survey.from_dict(report.survey.to_dict())
    for answer in ("Oui", "Non"):
        session = survey.start_session()
        session.answer("consent", answer)
        session.forward()
        match = alternative and answer == "Oui"
        visible = not match if placement == "branch" else match
        assert (session.current_name == "feedback") == visible


@pytest.mark.parametrize("placement", ["branch", "display"])
@pytest.mark.parametrize("case", [
    "conflict", "order", "dynamic", "extension", "script", "loop", "negative", "compound",
])
def test_absent_choice_does_not_hide_uncertain_logic(placement, case):
    data, group = absent_choice_source(placement)
    source = data["SurveyElements"][1]["Payload"]
    if case == "conflict":
        group["0"]["QuestionIDFromLocator"] = "QID2"
    elif case == "order":
        source["ChoiceOrder"].append("2")
    elif case == "dynamic":
        source["DynamicChoices"] = {"Type": "Dynamic", "DynamicType": "ChoiceGroup"}
    elif case == "extension":
        source["ExtraChoices"] = [2]
    elif case == "script":
        data["SurveyElements"][0]["Payload"]["QuestionJS"] = "custom()"
    elif case == "loop":
        group["0"]["QuestionIsInLoop"] = "yes"
    elif case == "negative":
        group["0"]["Operator"] = "NotSelected"
    else:
        group["1"] = dict(group["0"], Operator="NotSelected", Conjunction="Or")
    report = import_qsf(data)
    assert not report.inactive_choices
    feature = "BranchLogic" if placement == "branch" else "DisplayLogic"
    assert any(d.feature == feature for d in report.diagnostics)


def other_arm_source(even=False, reverse=False):
    from tests.surveys.test_qsf_native_randomization import randomizer

    data, group = absent_choice_source("display")
    elements = data["SurveyElements"]
    source, target = elements[3]["Payload"]["Flow"]
    locator = "q://QID1/SelectableChoice/7"
    group["0"].update(LeftOperand=locator, ChoiceLocator=locator)
    arms = [target, source] if reverse else [source, target]
    elements[3]["Payload"]["Flow"] = [randomizer(arms, SubSet=1, EvenPresentation=even)]
    return data, group


@pytest.mark.parametrize("even", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
def test_only_sibling_arm_has_the_choice(even, reverse):
    data, _ = other_arm_source(even, reverse)
    report = import_qsf(data, allocation_scope="study")
    assert not report.diagnostics
    (assignment,) = report.assignments
    draw = assignment["question" if even else "draw"]
    assert report.inactive_display_sources == [dict(
        qid="QID1", operator="Selected", display_qid="QID2", flow_id="FL_next",
        draw=draw, source_arm=int(reverse),
    )]
    saved = Survey.from_dict(report.survey.to_dict())
    first = saved.next_group()["group_name"]
    for index, value in enumerate(("0", "1") if even else (0.25, 0.75)):
        # Even a stale answer from another path cannot satisfy the rule.
        page = saved.next_group(first, {draw: value, "consent": "Oui"})
        if index == int(reverse):
            assert page["question_names"] == ["consent"]
        else:
            assert page["is_end"]


@pytest.mark.parametrize("case", ["repeat", "shuffle", "negative", "script", "unknown"])
def test_sibling_proof_requires_unique_placement_and_valid_positive_test(case):
    data, group = other_arm_source()
    elements = data["SurveyElements"]
    flow = elements[3]["Payload"]["Flow"]
    if case == "repeat":
        flow.append(dict(flow[0]["Flow"][0], FlowID="FL_later"))
    elif case == "shuffle":
        flow[0]["SubSet"] = 2
    elif case == "negative":
        group["0"]["Operator"] = "NotSelected"
    elif case == "script":
        elements[1]["Payload"]["QuestionJS"] = "custom()"
    else:
        group["0"]["QuestionIDFromLocator"] = "QID2"
    report = import_qsf(data)
    assert not report.inactive_display_sources
    if case == "shuffle":
        # A full shuffle can observe a prior answer, unlike the pick-one
        # above. A saved later answer cannot reveal the first page.
        from edsl.surveys.ordered_route import OrderedRoute

        assert not report.diagnostics
        saved = Survey.from_dict(report.survey.to_dict())
        assert saved.question_order["block_order"]
        assert OrderedRoute(saved).next("consent", {"consent": "Oui"}) == "feedback"
        assert OrderedRoute(saved).next("consent", {"consent": "Non"}) is None
        assert OrderedRoute(saved, ["feedback", "consent"]).first({"consent": "Oui"}) == "consent"
    else:
        assert any(d.feature == "DisplayLogic" for d in report.diagnostics)


def test_sibling_inside_a_shuffle_keeps_an_independent_or_condition():
    from tests.surveys.test_qsf_native_randomization import randomizer

    data, group = other_arm_source()
    elements = data["SurveyElements"]
    flow = elements[3]["Payload"]["Flow"]
    first = flow[0]["Flow"][0]
    for i in (3, 4):
        item = deepcopy(elements[1])
        item["PrimaryAttribute"] = item["Payload"]["QuestionID"] = f"QID{i}"
        item["Payload"]["DataExportTag"] = f"item{i}"
        elements.append(item)
        elements[2]["Payload"].append({
            "ID": f"BL_{i}", "BlockElements": [{"Type": "Question", "QuestionID": f"QID{i}"}],
        })
    flow[0]["Flow"][0] = randomizer([
        first, {"Type": "Block", "ID": "BL_3", "FlowID": "FL_3"},
    ], "FL_inner")
    flow.insert(0, {"Type": "Block", "ID": "BL_4", "FlowID": "FL_4"})
    other = "q://QID4/SelectableChoice/7"
    group["1"] = dict(group["0"], QuestionID="QID4", QuestionIDFromLocator="QID4",
                      LeftOperand=other, ChoiceLocator=other, Conjunction="Or")
    report = import_qsf(data)
    assert not report.diagnostics
    (proof,) = report.inactive_display_sources
    assert proof["qid"] == "QID1"
    saved = Survey.from_dict(report.survey.to_dict())
    for value in ("Oui", "Non"):
        session = saved.start_session()
        session.answer("item4", value)
        session.forward()
        session.answer(proof["draw"], 0.9)
        session.forward()
        assert (session.current_name == "feedback") == (value == "Oui")


@pytest.mark.parametrize("external", [False, True])
def test_unplaced_option_display_test_needs_a_complete_inventory(external):
    data, group = absent_choice_source("display")
    elements = data["SurveyElements"]
    archived = deepcopy(elements[1])
    archived["PrimaryAttribute"] = archived["Payload"]["QuestionID"] = "QID99"
    elements.append(archived)
    group["0"] = dict(
        displayed("QID99"), ChoiceLocator="q://QID99/SelectableChoice/7",
        LeftOperand="q://QID99/ChoiceDisplayed/7",
    )
    group["1"] = dict(
        displayed("QID1", "Selected"), Conjunction="Or",
        LeftOperand="q://QID1/SelectableChoice/7", ChoiceLocator="q://QID1/SelectableChoice/7",
    )
    if external:
        elements[3]["Payload"]["Flow"].append({"Type": "ReferenceSurvey", "FlowID": "FL_external"})
    report = import_qsf(data)
    if external:
        assert not report.inactive_display_sources
        assert any(d.feature == "DisplayLogic" for d in report.diagnostics)
        return
    assert report.inactive_display_sources == [dict(
        flow_id="FL_next", display_qid="QID2", qid="QID99", operator="Displayed", reason="unplaced"
    )]
    from tests.surveys.test_qsf_stratified_allocation import exposure_route

    for answer, show in [("Oui", True), ("Non", False)]:
        assert ("feedback" in exposure_route(report.survey, {"consent": answer})) == show


@pytest.mark.parametrize("operator", ["Displayed", "NotDisplayed"])
def test_text_only_message_with_legacy_input_locator_uses_its_draw_guard(operator):
    data = _repeated_message(operator)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[0]["Flow"].pop()
    test = flow[1]["BranchLogic"]["0"]["0"]
    test.update(ChoiceLocator="q://QIDnotice/ChoiceTextEntryValue",
                LeftOperand="q://QIDnotice/ChoiceDisplayed")
    report = import_qsf(data)
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    from tests.surveys.test_qsf_stratified_allocation import exposure_route

    (draw,) = report.assignments
    survey = Survey.from_dict(report.survey.to_dict())
    for value, seen in [(0.2, True), (0.8, False)]:
        route = exposure_route(survey, {draw["draw"]: value})
        assert ("follow" in route) == (seen == (operator == "Displayed"))
    test["LeftOperand"] += "/1"
    assert any(d.feature == "BranchLogic" for d in import_qsf(data).diagnostics)


def shuffled_follow_up_source():
    from tests.surveys.test_qsf_native_randomization import instrument, randomizer
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = instrument([["pick"], ["message"], ["follow"], ["other"], ["finish"]])
    elements = data["SurveyElements"]
    elements[0]["Payload"].update(
        QuestionType="MC", Selector="SAVR", ChoiceOrder=["1", "2"],
        Choices={"1": {"Display": "Skip"}, "2": {"Display": "Read"}},
    )
    elements[1]["Payload"].update(
        QuestionType="DB", Selector="TB",
        DisplayLogic=branch("QIDpick", "2", [], "unused")["BranchLogic"],
    )
    elements[2]["Payload"]["DisplayLogic"] = {
        "Type": "BooleanExpression", "0": {"Type": "If", "0": displayed("QIDmessage")},
    }
    flow = elements[-1]["Payload"]["Flow"]
    orders = []
    for i in range(2):
        pick, message, follow, other = [
            dict(node, FlowID=f"FL_{i}_{j}") for j, node in enumerate(flow[:4])
        ]
        section = {"Type": "Group", "FlowID": f"FL_section_{i}", "Flow": [pick, message, follow]}
        orders.append(randomizer([section, other], f"FL_shuffle_{i}"))
    flow[:] = [randomizer(orders, "FL_pick", SubSet=1, EvenPresentation=True), flow[-1]]
    return data


def test_each_shuffled_group_uses_its_own_earlier_block_answers():
    from tests.surveys.test_qsf_stratified_allocation import exposure_route

    data = shuffled_follow_up_source()
    report = import_qsf(data, allocation_scope="test")
    assert not any(d.feature in ("Randomizer", "DisplayLogic") for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    draw = report.assignments[0]["question"]
    for i in range(2):
        suffix = "_2" if i else ""
        for show in (True, False):
            answers = {draw: str(i), "pick": "Read", "pick_2": "Read"}
            answers["pick" + suffix] = "Read" if show else "Skip"
            route = exposure_route(survey, answers)
            assert ("message" + suffix in route) == show
            assert ("follow" + suffix in route) == show


def test_only_local_random_number_service_preserves_closed_inventory():
    data, _ = _inactive_gate()
    service = {
        "Type": "WebService",
        "FlowID": "FL_code",
        "URL": "https://reporting.qualtrics.com/projects/randomNumGen.php",
        "RequestParams": [{"key": "min", "value": "1"}, {"key": "max", "value": "99"}],
        "ResponseMap": [{"key": "random", "value": "confirmation"}],
    }
    data["SurveyElements"][3]["Payload"]["Flow"].insert(0, service)
    report = import_qsf(data)
    assert report.inactive_branch_sources[0]["qid"] == "QID99"
    assert any(p.get("kind") == "random_integer" for p in report.assignments)
    service["Headers"] = [{"key": "X-Test", "value": "other"}]
    assert not import_qsf(data).inactive_branch_sources


def _repeated_display(operator):
    data = _repeated_message(operator)
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    elements[2]["Payload"]["DisplayLogic"] = flow[1]["BranchLogic"]
    flow[1] = flow[1]["Flow"][0]
    return data


@pytest.mark.parametrize("operator", ["Displayed", "NotDisplayed"])
def test_question_display_after_a_draw_reads_each_submitted_message(operator):
    report = import_qsf(_repeated_display(operator))
    assert not any(d.feature == "DisplayLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    names = [r["edsl_names"][0] for r in report.questions if r["qid"] == "QIDnotice"]
    assert len(set(names)) == 2
    (draw,) = report.assignments
    for value, source in [(0.1, names[0]), (0.5, "other"), (0.9, names[1])]:
        session = survey.start_session()
        session.answer(draw["draw"], value)
        session.forward()
        assert session.current_name == source
        seen = source != "other"
        session.answer(source, "continued" if seen else "ok")
        session.forward()
        assert session.current_name == ("follow" if seen == (operator == "Displayed") else "finish")


@pytest.mark.parametrize("ambiguity", ["later", "same_shuffle", "duplicate_id"])
def test_display_cannot_read_a_message_without_a_known_predecessor(ambiguity):
    data = _repeated_display("NotDisplayed")
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    draw = flow[0]
    if ambiguity == "later":
        flow.append(dict(draw["Flow"][0], FlowID="FL_later"))
    if ambiguity == "same_shuffle":
        draw["Flow"].append(flow.pop(1))
        draw["SubSet"] = 4
    if ambiguity == "duplicate_id":
        draw["Flow"][2]["FlowID"] = draw["Flow"][0]["FlowID"]
    report = import_qsf(data)
    assert any(d.feature == "DisplayLogic" for d in report.diagnostics)


@pytest.mark.parametrize("operator", ["Displayed", "NotDisplayed"])
def test_in_page_followup_rechecks_message_visibility_before_submission(operator):
    from tests.surveys.test_qsf_native_randomization import instrument
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = instrument([["pick"], ["message", "follow"], ["finish"]])
    elements = data["SurveyElements"]
    elements[0]["Payload"].update(
        QuestionType="MC", Selector="SAVR", ChoiceOrder=["1", "2"],
        Choices={"1": {"Display": "Skip"}, "2": {"Display": "Read"}},
    )
    elements[1]["Payload"].update(
        QuestionType="DB", Selector="TB",
        DisplayLogic=branch("QIDpick", "2", [], "unused")["BranchLogic"],
    )
    logic = {"Type": "BooleanExpression", "inPage": True,
             "0": {"Type": "If", "0": displayed("QIDmessage", operator)}}
    elements[2]["Payload"]["InPageDisplayLogic"] = logic
    report = import_qsf(data)
    assert not any(d.feature == "DisplayLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    first = next(iter(survey.question_groups))
    for value, seen in [("Read", True), ("Skip", False)]:
        page = survey.next_group(first, {"pick": value, "message": "continued"})
        assert ("message" in page["question_names"]) == seen
        assert ("follow" in page["question_names"]) == (seen == (operator == "Displayed"))
    logic["0"]["0"]["QuestionIDFromLocator"] = "QIDother"
    assert any(d.feature == "DisplayLogic" for d in import_qsf(data).diagnostics)


def future_gate():
    data, group = _inactive_gate()
    elements = data["SurveyElements"]
    future = deepcopy(elements[1])
    future["PrimaryAttribute"] = future["Payload"]["QuestionID"] = "QID99"
    future["Payload"]["DataExportTag"] = "plan"
    elements.append(future)
    elements[2]["Payload"][1]["BlockElements"].append({"Type": "Question", "QuestionID": "QID99"})
    return data, group


@pytest.mark.parametrize("operator", ["Selected", "Displayed"])
def test_later_question_cannot_trigger_early_stop_or_hide_a_live_disjunct(operator):
    data, group = future_gate()
    if operator == "Displayed":
        group["0"] = displayed("QID99")
    group["1"] = dict(
        displayed("QID1", "Selected"), Conjunction="Or",
        ChoiceLocator="q://QID1/SelectableChoice/3", LeftOperand="q://QID1/SelectableChoice/3",
    )
    original = deepcopy(data)
    report = import_qsf(data)
    assert original == data
    assert report.inactive_branch_sources == [dict(
        flow_id="FL_gate", qid="QID99", operator=operator,
        definition_present=True, reason="before_first_placement",
    )]
    survey = Survey.from_dict(report.survey.to_dict())
    assert "plan" in survey.question_names
    for answer, next_name in [("Oui", "feedback"), ("Non", report.flow_endings[0]["question"])]:
        session = survey.start_session()
        session.answer("consent", answer)
        session.forward()
        assert session.current_name == next_name


@pytest.mark.parametrize("case", [
    "duplicate", "negative", "script", "locator", "choice", "earlier", "missing",
    "reference", "default", "shuffled", "opaque_sibling", "dynamic", "earlier_draw",
])
def test_before_first_placement_requires_unambiguous_order_and_source(case):
    data, group = future_gate()
    elements = data["SurveyElements"]
    flow = elements[3]["Payload"]["Flow"]
    question = elements[-1]["Payload"]
    if case == "duplicate":
        flow[0]["FlowID"] = flow[1]["FlowID"]
    elif case == "negative":
        group["0"]["Operator"] = "NotSelected"
    elif case == "script":
        question["QuestionJS"] = "custom()"
    elif case == "locator":
        group["0"]["QuestionIDFromLocator"] = "QID2"
    elif case == "choice":
        question["Choices"].pop("3")
    elif case == "earlier":
        flow.insert(0, dict(flow[-1], FlowID="FL_early"))
    elif case == "missing":
        flow.insert(0, dict(Type="Block", ID="BL_unknown", FlowID="FL_early"))
    elif case == "reference":
        flow.insert(0, dict(Type="ReferenceSurvey", FlowID="FL_early"))
    elif case == "default":
        question["DefaultChoices"] = {"3": True}
    elif case == "dynamic":
        question["DynamicChoices"] = {"Type": "Dynamic"}
    else:
        draw = dict(Type="BlockRandomizer", FlowID="FL_draw", SubSet=2, EvenPresentation=False)
        if case == "shuffled":
            flow[1:] = [dict(draw, Flow=flow[1:])]
        elif case == "earlier_draw":
            flow.insert(0, dict(draw, Flow=[dict(flow[-1], FlowID="FL_early"), flow.pop(0)]))
        else:
            flow[1] = dict(draw, Flow=[flow[1], dict(Type="ReferenceSurvey", FlowID="FL_ext")])
    report = import_qsf(data)
    assert not any(r.get("reason") == "before_first_placement" for r in report.inactive_branch_sources)


def test_later_external_step_does_not_supply_an_earlier_answer():
    data, _ = future_gate()
    flow = data["SurveyElements"][3]["Payload"]["Flow"]
    flow.insert(2, dict(Type="WebService", FlowID="FL_service"))
    report = import_qsf(data)
    assert report.inactive_branch_sources[0]["reason"] == "before_first_placement"
    assert any(d.feature == "WebService" for d in report.diagnostics)


def test_empty_predicate_still_needs_review_when_it_controls_a_stop():
    data, _ = future_gate()
    flow = data["SurveyElements"][3]["Payload"]["Flow"]
    flow[1]["BranchLogic"] = {"Type": "BooleanExpression"}
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
    assert not any(a.get("kind") == "empty_branch" for a in report.assignments)


def after_library():
    from tests.surveys.test_qsf_native_randomization import instrument

    data = instrument([["intro"], ["follow"], ["finish"]])
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[1:2] = [
        {"Type": "ReferenceSurvey", "ID": "LS_example", "LibraryID": "UR_example", "FlowID": "FL_library"},
        {"Type": "EmbeddedData", "FlowID": "FL_write", "EmbeddedData": [
            {"Type": "Custom", "Field": "Group", "Value": "Control"},
        ]},
        {"Type": "Branch", "FlowID": "FL_read", "BranchLogic": {
            "Type": "BooleanExpression", "0": {"Type": "If", "0": {
                "Type": "Expression", "LogicType": "EmbeddedField", "LeftOperand": "Group",
                "Operator": "EqualTo", "RightOperand": "Control",
            }},
        }, "Flow": [flow[1]]},
    ]
    return data


@pytest.mark.parametrize("value,shown", [("Control", True), ("Treatment", False)])
@pytest.mark.parametrize("outline", [True, False])
def test_local_write_after_opaque_action_keeps_library_warning(value, shown, outline):
    from tests.surveys.test_qsf_stratified_allocation import exposure_route

    data = after_library()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if outline:
        flow[1]["Flow"] = [{"Type": "Standard", "ID": "BL_missing"}]
    flow[2]["EmbeddedData"][0]["Value"] = value
    result = import_qsf(data)
    assert any(d.feature == "LibrarySurvey" for d in result.diagnostics)
    assert not any(d.feature == "BranchLogic" for d in result.diagnostics)
    saved = Survey.from_dict(result.survey.to_dict())
    assert ("follow" in exposure_route(saved, {})) == shown


@pytest.mark.parametrize("issue", ["gap", "pipe", "duplicate", "other", "metadata"])
def test_ambiguous_assignment_keeps_branch_review(issue):
    data = after_library()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    entries = flow[2]["EmbeddedData"]
    if issue == "gap":
        flow[1], flow[2] = flow[2], flow[1]
    if issue == "pipe":
        entries[0]["Value"] = "${e://Field/Group}"
    if issue == "duplicate":
        entries.append({"Type": "Custom", "Field": "group", "Value": "Other"})
    if issue == "other":
        flow[3]["BranchLogic"]["0"]["0"]["LeftOperand"] = "Other"
    if issue == "metadata":
        entries[0]["FlowOnly"] = True
    result = import_qsf(data)
    assert any(d.feature == "BranchLogic" for d in result.diagnostics)


def deleted_choice_gate():
    data, group = _inactive_gate()
    elements = data["SurveyElements"]
    elements[2]["Payload"].append({
        "Type": "Trash", "ID": "BL_trash",
        "BlockElements": [{"Type": "Question", "QuestionID": "QID45"}],
    })
    deleted = deepcopy(elements[1])
    deleted["PrimaryAttribute"] = deleted["Payload"]["QuestionID"] = "QID45"
    elements.append(deleted)
    group["0"].update(ChoiceLocator="q://QID45/SelectableChoice/3",
                      LeftOperand="q://QID45/SelectableChoice/3")
    return data, group


def test_conflicting_ids_are_inactive_only_when_neither_can_supply_an_answer():
    data, group = deleted_choice_gate()
    group["1"] = dict(displayed("QID1", "Selected"), Conjunction="Or",
                      ChoiceLocator="q://QID1/SelectableChoice/3", LeftOperand="q://QID1/SelectableChoice/3")
    original = deepcopy(data)
    report = import_qsf(data, include_archived_questions=True)
    assert data == original
    assert report.inactive_branch_sources == [dict(
        flow_id="FL_gate", qid="QID99", definition_present=False, operator="Selected",
        reason="deleted_choice_locator", locator_qid="QID45", choice_id="3",
    )]
    assert any(d.feature == "InactiveSelection" for d in report.diagnostics)
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    saved = Survey.from_dict(report.survey.to_dict())
    for value, target in [("Oui", "feedback"), ("Non", report.flow_endings[0]["question"])]:
        session = saved.start_session()
        session.answer("consent", value)
        session.forward()
        assert session.current_name == target


@pytest.mark.parametrize("case", ["negative", "loop", "mismatch", "id_live", "locator_live", "other_block",
                                  "default", "choice", "duplicate", "script", "missing_block"])
def test_conflicting_ids_remain_unresolved_with_ambiguous_sources(case):
    data, group = deleted_choice_gate()
    test = group["0"]
    elements = data["SurveyElements"]
    blocks = elements[2]["Payload"]
    if case == "negative":
        test["Operator"] = "NotSelected"
    elif case == "loop":
        test["QuestionIsInLoop"] = "yes"
    elif case == "mismatch":
        test["LeftOperand"] = "q://QID1/SelectableChoice/3"
    elif case == "id_live":
        test["QuestionID"] = test["QuestionIDFromLocator"] = "QID1"
    elif case == "locator_live":
        test["LeftOperand"] = test["ChoiceLocator"] = "q://QID1/SelectableChoice/3"
    elif case == "other_block":
        blocks[-1]["Type"] = "Standard"
    elif case == "default":
        elements[-1]["Payload"]["DefaultChoices"] = {"3": {"Selected": True}}
    elif case == "choice":
        test["LeftOperand"] = test["ChoiceLocator"] = "q://QID45/SelectableChoice/8"
    elif case == "duplicate":
        elements.append(deepcopy(elements[-1]))
    elif case == "script":
        elements[1]["Payload"]["QuestionJS"] = "custom();"
    else:
        elements[3]["Payload"]["Flow"].append({"Type": "Block", "ID": "BL_unknown"})
    report = import_qsf(data)
    assert not report.inactive_branch_sources
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
