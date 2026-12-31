from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_page_timers import conditional_source
from tests.surveys.test_qsf_native_randomization import randomizer


def source():
    data, block, timer, member = conditional_source()
    del timer["DisplayLogic"]
    logic = member.pop("DisplayLogic")
    member["InPageDisplayLogic"] = dict(logic, inPage=True)
    block["BlockElements"].pop(
        -2
    )  # Keep the unconditional closing prompt on the timed page.
    return data, block, member


@pytest.mark.parametrize("use_display_logic_key", [False, True])
def test_completed_page_answer_controls_visible_members_of_timed_page(
    use_display_logic_key,
):
    data, _, member = source()
    if use_display_logic_key:
        member["DisplayLogic"] = member.pop("InPageDisplayLogic")
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    for answer, expected in [("Oui", ["feedback", "closing"]), ("Non", ["closing"])]:
        page = survey.next_group(survey.next_group()["group_name"], {"consent": answer})
        assert (
            page["group_name"] == timer["page"]["group"]
            and page["question_names"] == expected
        )


def test_mixed_live_conditions_keep_the_timer_on_the_complete_group():
    from edsl.surveys.in_page_conditions import group_navigation_survey, is_visible

    data, block, _ = source()
    block["BlockElements"].pop(1)
    report = import_qsf(data)
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    survey = Survey.from_dict(report.survey.to_dict())
    group = group_navigation_survey(survey, report.in_page_conditions).next_group()
    assert group["group_name"] == timer["page"]["group"]
    assert group["question_names"] == ["consent", "feedback", "closing"]
    for answer in (None, "Oui", "Non"):
        answers = {"consent": answer}
        visible = is_visible(report.in_page_conditions["feedback"], answers)
        assert visible == (answer == "Oui")
        assert ("feedback" in survey.next_group(None, answers)["question_names"]) == visible


@pytest.mark.parametrize(
    "variant",
    [
        "unanchored",
        "conflicting",
        "source_skip",
        "reordered",
        "different_guard",
    ],
)
def test_reactive_or_unproven_previous_answers_still_require_review(variant):
    data, block, member = source()
    elements = block["BlockElements"]
    if variant == "unanchored":
        elements.pop()
    elif variant == "conflicting":
        member["DisplayLogic"] = dict(member["InPageDisplayLogic"], inPage=False)
        member["DisplayLogic"]["0"] = deepcopy(member["DisplayLogic"]["0"])
        member["DisplayLogic"]["0"]["0"]["Operator"] = "NotSelected"
    elif variant == "source_skip":
        elements.insert(
            0,
            {
                "Type": "Question",
                "QuestionID": "QID4",
                "SkipLogic": [
                    {"Condition": "Displayed", "SkipToDestination": "ENDOFBLOCK"}
                ],
            },
        )
    else:
        blocks = data["SurveyElements"][2]["Payload"]
        blocks.append(
            {
                "ID": "BL_results",
                "Description": "Results",
                "BlockElements": elements[2:],
            }
        )
        block["BlockElements"] = elements[:1]
        flow = data["SurveyElements"][3]["Payload"]["Flow"]
        (first,) = flow
        result = {"Type": "Block", "FlowID": "FL_results", "ID": "BL_results"}
        if variant == "reordered":
            flow[:] = [randomizer([first, result], SubSet=2)]
        else:
            # An external condition gates only the source page.
            flow[:] = [
                {
                    "Type": "Branch",
                    "FlowID": "FL_unknown",
                    "BranchLogic": {"Type": "unknown"},
                    "Flow": [first],
                },
                result,
            ]
    report = import_qsf(data)
    assert all("reason" in t for t in report.page_timers)


def test_unentered_arm_skips_its_result_even_when_the_source_answer_is_missing():
    from tests.surveys.test_qsf_stratified_allocation import branch

    data, block, _ = source()
    elements = data["SurveyElements"]
    entry = deepcopy(
        next(
            e
            for e in elements
            if e["Element"] == "SQ" and e["Payload"]["QuestionID"] == "QID1"
        )
    )
    entry.update(PrimaryAttribute="QIDroute")
    entry["Payload"].update(QuestionID="QIDroute", DataExportTag="route")
    elements.append(entry)
    blocks = elements[2]["Payload"]
    blocks.extend(
        [
            {
                "ID": "BL_entry",
                "BlockElements": [{"Type": "Question", "QuestionID": "QIDroute"}],
            },
            {"ID": "BL_result", "BlockElements": block["BlockElements"][2:]},
        ]
    )
    block["BlockElements"] = block["BlockElements"][:1]
    flow = elements[3]["Payload"]["Flow"]
    (first,) = flow
    results = {"Type": "Block", "FlowID": "FL_results", "ID": "BL_result"}
    arm = branch("QIDroute", 7, [first, results], "FL_arm")
    flow[:] = [{"Type": "Block", "FlowID": "FL_enter", "ID": "BL_entry"}, arm]
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    (rule,) = survey.rule_collection.applicable_rules(
        survey.question_names.index("feedback"), before_rule=True
    )
    assert rule.evaluate({"route.answer": "Non"})
    assert not rule.evaluate({"route.answer": "Oui", "consent.answer": "Oui"})
    assert rule.evaluate({"route.answer": "Oui", "consent.answer": "Non"})
    # If the result is reachable on routes that bypass the source block, the
    # source answer cannot supply its display predicate.
    arm["Flow"].pop()
    flow.append(results)
    assert (
        "Untranslated question display predicate"
        in import_qsf(data).page_timers[0]["reason"]
    )


def conditional_choice_branches():
    from tests.surveys.test_qsf_page_timers import source as timed_source
    from tests.surveys.test_qsf_stratified_allocation import branch

    data, block, _ = timed_source()
    elements = data["SurveyElements"]
    entry = deepcopy(next(e for e in elements if e.get("PrimaryAttribute") == "QID1"))
    entry.update(PrimaryAttribute="QIDroute")
    entry["Payload"].update(QuestionID="QIDroute", DataExportTag="route")
    elements.append(entry)
    blocks = elements[2]["Payload"]
    blocks.extend(
        [
            {
                "ID": "BL_entry",
                "BlockElements": [{"Type": "Question", "QuestionID": "QIDroute"}],
            },
            {"ID": "BL_result", "BlockElements": block["BlockElements"][2:]},
        ]
    )
    block["BlockElements"] = block["BlockElements"][:1]
    flow = elements[3]["Payload"]["Flow"]
    (first,) = flow
    source_arm = branch("QIDroute", 7, [first], "FL_arm")
    result = {"Type": "Block", "FlowID": "FL_results", "ID": "BL_result"}
    result_arm = branch("QID1", 7, [result], "FL_followup")
    flow[:] = [
        {"Type": "Block", "FlowID": "FL_enter", "ID": "BL_entry"},
        source_arm,
        result_arm,
    ]
    return data, result_arm["BranchLogic"]["0"]["0"]


def test_flow_branch_reads_selection_from_conditionally_visited_page():
    data, _ = conditional_choice_branches()
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    first = survey.next_group()
    assert first["question_names"] == ["route"]
    assert survey.next_group(first["group_name"], {"route": "Non"})["is_end"]
    choice = survey.next_group(first["group_name"], {"route": "Oui"})
    assert choice["question_names"] == ["consent"]
    for answer in ({}, {"consent": None}, {"consent": "Non"}, {"consent": "Oui"}):
        page = survey.next_group(choice["group_name"], {"route": "Oui", **answer})
        if answer.get("consent") == "Oui":
            assert page["question_names"] == ["feedback"]
            assert page["group_name"] == timer["page"]["group"]
        else:
            assert page["is_end"]


def test_negative_choice_branch_requires_a_visit_before_timing_feedback():
    data, test = conditional_choice_branches()
    test["Operator"] = "NotSelected"
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    first = survey.next_group()["group_name"]
    assert survey.next_group(first, {"route": "Non"})["is_end"]
    choice = survey.next_group(first, {"route": "Oui"})
    assert choice["question_names"] == ["consent"]
    for answer in (None, "Non", "Oui"):
        page = survey.next_group(choice["group_name"], {"route": "Oui", "consent": answer})
        if answer == "Oui":
            assert page["is_end"]
        else:
            assert page["question_names"] == ["feedback"]
            assert page["group_name"] == timer["page"]["group"]


@pytest.mark.parametrize(
    "change",
    [
        {"QuestionIDFromLocator": "QIDroute"},
        {"QuestionIsInLoop": "yes"},
        {"ChoiceLocator": "q://QIDroute/SelectableChoice/7"},
    ],
)
def test_ambiguous_conditional_choice_branch_keeps_review_finding(change):
    data, test = conditional_choice_branches()
    test.update(change)
    assert import_qsf(data).page_timers[0]["reason"] == "Untranslated branch predicate"


def local_display_source():
    from tests.surveys.test_qsf_native_randomization import instrument
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = instrument([("route",), ("choice", "followup"), ("closing",)])
    elements = data["SurveyElements"]
    for entry in elements[:2]:
        entry["Payload"].update(
            QuestionType="MC", Selector="SAVR",
            Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}},
            ChoiceOrder=[1, 2],
        )
    logic = branch("QIDchoice", 1, [], "unused")["BranchLogic"]
    elements[2]["Payload"]["DisplayLogic"] = logic
    flow = elements[-1]["Payload"]["Flow"]
    entry, block, end = flow
    flow[:] = [entry, branch("QIDroute", 1, [block], "FL_first"), end]
    return data


def test_followup_uses_the_choice_from_its_own_block_visit():
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = local_display_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    again = dict(flow[1]["Flow"][0], FlowID="FL_again")
    flow.insert(2, branch("QIDroute", 2, [again], "FL_second"))
    report = import_qsf(data)
    assert not any(d.feature == "DisplayLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    visits = {}
    for row in report.questions:
        visits.setdefault(row["flow_id"], {})[row["qid"]] = row["edsl_names"][0]
    for flow_id, selection in [("FL_1", "Yes"), ("FL_again", "No")]:
        this = visits[flow_id]
        other = visits["FL_again" if flow_id == "FL_1" else "FL_1"]
        start = survey.next_group()
        choice = survey.next_group(start["group_name"], {"route": selection})
        assert choice["question_names"] == [this["QIDchoice"]]
        for answer in ("Yes", "No", None):
            answers = {"route": selection, this["QIDchoice"]: answer, other["QIDchoice"]: "Yes"}
            page = survey.next_group(choice["group_name"], answers)
            expected = this["QIDfollowup"] if answer == "Yes" else "closing"
            assert page["question_names"] == [expected]


def test_followup_can_read_a_guarded_choice_in_a_preceding_block():
    data = local_display_source()
    elements = data["SurveyElements"]
    blocks = elements[-2]["Payload"]
    blocks[2]["BlockElements"].insert(0, blocks[1]["BlockElements"].pop())
    report = import_qsf(data)
    assert not any(d.feature == "DisplayLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    index = survey.question_names.index("followup")
    rule, = survey.rule_collection.applicable_rules(index, before_rule=True)
    assert rule.evaluate({"route.answer": "No"})
    assert rule.evaluate({"route.answer": "Yes", "choice.answer": "No"})
    assert not rule.evaluate({"route.answer": "Yes", "choice.answer": "Yes"})


def test_same_page_rule_survives_serialization_and_only_defers_its_own_predicate():
    from edsl.coop.coop_humanize_schema import validate_humanize_schema
    from edsl.surveys.in_page_conditions import group_navigation_survey

    data = local_display_source()
    data["SurveyElements"][2]["Payload"]["DisplayLogic"]["inPage"] = True
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    assert report.humanize_schema["survey"]["in_page_conditions"] == {
        "followup": {"source": "choice", "option": "Yes"}
    }
    validate_humanize_schema(survey, report.humanize_schema)
    view = group_navigation_survey(survey, report.in_page_conditions)
    first = view.next_group()["group_name"]
    assert view.next_group(first, {"route": "Yes"})["question_names"] == ["choice", "followup"]
    assert view.next_group(first, {"route": "No"})["question_names"] == ["closing"]
    assert survey.next_question("choice", {"route": "Yes", "choice": "No"}).question_name == "closing"
    assert survey.next_question("choice", {"route": "Yes", "choice": "Yes"}).question_name == "followup"


def test_compound_checkbox_and_radio_conditions_use_the_same_answers_in_both_modes():
    from edsl import QuestionCheckBox, QuestionFreeText, QuestionMultipleChoice
    from edsl.surveys.in_page_conditions import (
        ChoiceGroup, choice_skip_expression, group_navigation_survey, is_visible,
        validate_in_page_conditions,
    )

    survey = Survey([
        QuestionCheckBox(question_name="colors", question_text="Colors?", question_options=["Red", "Blue"]),
        QuestionMultipleChoice(question_name="color", question_text="Favorite?", question_options=["Red", "Blue"]),
        QuestionFreeText(question_name="why", question_text="Why?"),
    ])
    survey.add_question_group("colors", "why", "page")
    for op in ("all", "any"):
        test = ChoiceGroup(operator=op, terms=[{"source": "colors", "option": "Red"}, {"source": "color", "option": "Blue"}])
        saved = Survey.from_dict(survey.to_dict())
        validate_in_page_conditions(saved, {"why": test}, "group")
        saved.add_skip_rule("why", choice_skip_expression(test, saved))
        view = group_navigation_survey(saved, {"why": test})
        assert view.next_group()["question_names"] == ["colors", "color", "why"]
        for colors in (None, [], ["Blue"], ["Blue", "Red"]):
            for color in (None, "Red", "Blue"):
                answers = {"colors": colors, "color": color}
                expected = (all if op == "all" else any)(["Red" in (colors or []), color == "Blue"])
                assert is_visible(test, answers) == expected
                assert ("why" in saved.next_group(None, answers)["question_names"]) == expected


def test_local_negative_selection_uses_this_visit_and_checks_the_enclosing_arm():
    data = local_display_source()
    elements = data["SurveyElements"]
    elements[2]["Payload"]["DisplayLogic"]["0"]["0"]["Operator"] = "NotSelected"
    report = import_qsf(data)
    assert not any(d.feature == "DisplayLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    start = survey.next_group()
    for selection, expected in [("Yes", "closing"), ("No", "followup"), (None, "followup")]:
        page = survey.next_group(start["group_name"], {"route": "Yes"})
        assert page["question_names"] == ["choice"]
        next_page = survey.next_group(page["group_name"], {"route": "Yes", "choice": selection})
        assert next_page["question_names"] == [expected]
    bypass = survey.next_group(start["group_name"], {"route": "No"})
    assert bypass["question_names"] == ["closing"]


@pytest.mark.parametrize("checkbox", [True, False])
def test_negative_display_updates_with_choice_and_respects_branch(checkbox):
    from edsl.surveys.in_page_conditions import group_navigation_survey, is_visible

    data = local_display_source()
    if checkbox:
        data["SurveyElements"][1]["Payload"]["Selector"] = "MAVR"
    logic = data["SurveyElements"][2]["Payload"]["DisplayLogic"]
    logic["0"]["0"]["Operator"] = "NotSelected"
    logic["inPage"] = True
    report = import_qsf(data)
    condition = report.in_page_conditions["followup"]
    assert report.humanize_schema["survey"]["in_page_conditions"]["followup"] == {
        "source": "choice", "option": "Yes", "operator": "not_selected"
    }
    survey = Survey.from_dict(report.survey.to_dict())
    grouped = group_navigation_survey(survey, report.in_page_conditions)
    first = grouped.next_group()["group_name"]
    assert grouped.next_group(first, {"route": "No"})["question_names"] == ["closing"]
    assert grouped.next_group(first, {"route": "Yes"})["question_names"] == ["choice", "followup"]
    assert not is_visible(condition, {})
    for option in (None, "No", "Yes"):
        value = ([option] if option else []) if checkbox else option
        answers = {"route": "Yes", "choice": value}
        assert is_visible(condition, answers) == (option != "Yes")
        target = survey.next_question("choice", answers).question_name
        assert target == ("closing" if option == "Yes" else "followup")


def test_skip_and_display_read_the_write_in_from_each_repeated_block(tmp_path):
    data = local_display_source()
    elements = data["SurveyElements"]
    choice = elements[1]["Payload"]
    choice["Choices"]["2"]["TextEntry"] = "true"
    locator = "q://QIDchoice/ChoiceTextEntryValue/2"
    logic = elements[2]["Payload"]["DisplayLogic"]
    logic["0"]["0"].update(Operator="Empty", ChoiceLocator=locator)
    block = elements[-2]["Payload"][1]
    block["BlockElements"][0]["SkipLogic"] = [{
        "Condition": "Empty", "ChoiceLocator": locator, "SkipToDestination": "QIDfollowup"
    }]
    flow = elements[-1]["Payload"]["Flow"]
    first = flow[1]["Flow"][0]
    flow[1:2] = [first, dict(first, FlowID="FL_second")]
    report = import_qsf(data)
    assert not any(d.feature in ("DisplayLogic", "SkipLogic") for d in report.diagnostics)
    assert [s["destination"] for s in report.skips] == ["followup", "followup_2"]
    report.survey.git.save(tmp_path / "visits")
    survey = Survey.git.load(tmp_path / "visits", sync_coop=False)
    for value, expected in [("No: text", "closing"), ("Yes", "followup_2"), (None, "followup_2")]:
        answers = {"choice": "No: old", "choice_2": value}
        assert survey.next_question("choice_2", answers).question_name == expected


@pytest.mark.parametrize("operator", ["Selected", "NotSelected"])
def test_nested_choice_decision_uses_the_current_visit(operator):
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = local_display_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    entry, outer, end = flow
    del data["SurveyElements"][2]["Payload"]["DisplayLogic"]
    follow = branch("QIDchoice", 1, [end], "FL_follow")
    follow["BranchLogic"]["0"]["0"]["Operator"] = operator
    outer["Flow"].append(follow)
    other = deepcopy(outer)
    other["FlowID"] = "FL_other"
    other["BranchLogic"]["0"]["0"]["ChoiceLocator"] = "q://QIDroute/SelectableChoice/2"
    other["Flow"][0]["FlowID"] = "FL_again"
    other["Flow"][1]["FlowID"] = "FL_again_follow"
    other["Flow"][1]["Flow"][0]["FlowID"] = "FL_again_end"
    flow[:] = [entry, outer, other]
    report = import_qsf(data)
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    for route, suffix in [("Yes", ""), ("No", "_2")]:
        group = survey.next_group()
        page = survey.next_group(group["group_name"], {"route": route})
        assert "choice" + suffix in page["question_names"]
        for value in ("Yes", "No", None):
            answers = {"route": route, "choice" + suffix: value}
            result = survey.next_group(page["group_name"], answers)
            if (operator == "Selected") == (value == "Yes"):
                assert result["question_names"] == ["closing" + suffix]
            else:
                assert result["is_end"]


@pytest.mark.parametrize("operator", ["Selected", "NotSelected"])
def test_cross_branch_choice_requires_the_conditional_question_to_be_shown(operator):
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = local_display_source()
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    entry, outer, end = flow
    block = outer["Flow"][0]
    elements[1]["Payload"]["DisplayLogic"] = branch("QIDroute", 1, [], "unused")["BranchLogic"]
    del elements[2]["Payload"]["DisplayLogic"]
    follow = branch("QIDchoice", 1, [end], "FL_follow")
    follow["BranchLogic"]["0"]["0"]["Operator"] = operator
    flow[:] = [entry, block, follow]
    report = import_qsf(data)
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    for route, choice in [("No", None), ("Yes", None), ("Yes", "Yes"), ("Yes", "No")]:
        answers = {"route": route}
        page = survey.next_group(survey.next_group()["group_name"], answers)
        assert ("choice" in page["question_names"]) == (route == "Yes")
        if choice:
            answers["choice"] = choice
        result = survey.next_group(page["group_name"], answers)
        match = route == "Yes" and ((choice == "Yes") == (operator == "Selected"))
        assert result["is_end"] == (not match)


def test_implicit_submit_pipes_only_the_current_block_visit(tmp_path):
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = local_display_source()
    data["SurveyElements"][2]["Payload"]["QuestionText"] = (
        "You chose ${q://QIDchoice/ChoiceGroup/SelectedChoices}."
    )
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    second = dict(flow[1]["Flow"][0], FlowID="FL_again")
    flow.insert(2, branch("QIDroute", 2, [second], "FL_second"))
    report = import_qsf(data)
    assert not any(d.feature == "PipedText" for d in report.diagnostics)
    path = tmp_path / "followups.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    for suffix, other in (("", "_2"), ("_2", "")):
        q = survey["followup" + suffix]
        context = {"choice" + other: {"answer": "No"}}
        assert q.render(context).question_text == "You chose ."
        context["choice" + suffix] = {"answer": "Yes"}
        assert q.render(context).question_text == "You chose Yes."
        assert survey.get_question_group("choice" + suffix) != survey.get_question_group(q.question_name)


@pytest.mark.parametrize("reactive", [True, False])
def test_open_page_answer_pipe_is_not_bound_without_submit(reactive):
    data = local_display_source()
    follow = data["SurveyElements"][2]["Payload"]
    follow["QuestionText"] = "${q://QIDchoice/ChoiceGroup/SelectedChoices}"
    if reactive:
        follow["DisplayLogic"]["inPage"] = True
    else:
        del follow["DisplayLogic"]
    assert any(d.feature == "PipedText" for d in import_qsf(data).diagnostics)


@pytest.mark.parametrize("selector", ["SAVR", "MAVR"])
@pytest.mark.parametrize("operator", ["Selected", "NotSelected"])
@pytest.mark.parametrize("target", ["1", "2"])
def test_reactive_inline_choice_matches_the_option_even_after_typing(selector, operator, target):
    from edsl.surveys.in_page_conditions import group_navigation_survey, is_visible
    from edsl.coop.coop_humanize_schema import validate_humanize_schema

    data = local_display_source()
    source, dest = [e["Payload"] for e in data["SurveyElements"][1:3]]
    source["Selector"] = selector
    source["Choices"]["1"]["TextEntry"] = "true"
    logic = dest["DisplayLogic"]
    logic["inPage"] = True
    logic["0"]["0"].update(Operator=operator, ChoiceLocator=f"q://QIDchoice/SelectableChoice/{target}")
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    condition = report.in_page_conditions["followup"]
    validate_humanize_schema(survey, report.humanize_schema)
    assert not is_visible(condition, {})
    view = group_navigation_survey(survey, report.in_page_conditions)
    first = view.next_group()["group_name"]
    assert view.next_group(first, {"route": "Yes"})["question_names"] == ["choice", "followup"]
    for raw, selected in [("Yes", "1"), ("Yes: No {{ literal }} '", "1"), ("No", "2"), (None, None)]:
        value = [raw] if raw and selector == "MAVR" else raw
        visible = (selected == target) == (operator == "Selected")
        assert is_visible(condition, {"choice": value}) == visible
        next_item = survey.next_question("choice", {"route": "Yes", "choice": value})
        assert next_item.question_name == ("followup" if visible else "closing")


def test_write_in_condition_requires_a_real_text_entry_option():
    from edsl.surveys.in_page_conditions import WriteInChoice, validate_in_page_conditions

    data = local_display_source()
    data["SurveyElements"][2]["Payload"]["DisplayLogic"]["inPage"] = True
    report = import_qsf(data)
    term = WriteInChoice(source="choice", option="Yes", operator="write_in_selected")
    with pytest.raises(ValueError, match="Unknown choice"):
        validate_in_page_conditions(report.survey, {"followup": term}, "group")


@pytest.mark.parametrize("separate_page", [False, True])
def test_followup_after_screening_exit_preserves_the_source_page(separate_page):
    from edsl.surveys.in_page_conditions import group_navigation_survey, is_visible

    data, block, _ = source()
    elements = block["BlockElements"]
    elements.pop(1)
    screen = deepcopy(data["SurveyElements"][1])
    screen["PrimaryAttribute"] = "QID5"
    screen["Payload"].update(QuestionID="QID5", DataExportTag="screen")
    data["SurveyElements"].append(screen)

    def exit_on_no(qid):
        return {
            "Type": "Question",
            "QuestionID": qid,
            "SkipLogic": [{
                "Condition": "Selected",
                "ChoiceLocator": f"q://{qid}/SelectableChoice/3",
                "SkipToDestination": "ENDOFSURVEY",
            }],
        }

    elements.insert(0, exit_on_no("QID5"))
    if separate_page:
        elements[1] = exit_on_no("QID1")
    report = import_qsf(data)
    assert all(skip["status"] == "compiled" for skip in report.skips)
    assert not any(d.feature == "DisplayLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    view = group_navigation_survey(survey, report.in_page_conditions)
    first = view.next_group()
    assert first["question_names"] == ["screen"]
    assert view.next_group(first["group_name"], {"screen": "Non"})["is_end"]
    second = view.next_group(first["group_name"], {"screen": "Oui"})
    if separate_page:
        assert not report.in_page_conditions
        assert second["question_names"] == ["consent"]
        for choice in ("Oui", "Non"):
            last = view.next_group(second["group_name"], {"screen": "Oui", "consent": choice})
            if choice == "Non":
                assert last["is_end"]
            else:
                assert last["question_names"] == ["feedback", "closing"]
    else:
        assert second["question_names"] == ["consent", "feedback", "closing"]
        for choice in ("Oui", "Non"):
            assert is_visible(report.in_page_conditions["feedback"], {"consent": choice}) == (
                choice == "Oui"
            )


@pytest.mark.parametrize("operator", ["Selected", "NotSelected"])
def test_reactive_tag_after_a_page_break_uses_only_this_visit(operator):
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = local_display_source()
    elements = data["SurveyElements"]
    logic = elements[2]["Payload"]["DisplayLogic"]
    logic.update(inPage=True)
    logic["0"]["0"]["Operator"] = operator
    elements[-2]["Payload"][1]["BlockElements"].insert(1, {"Type": "Page Break"})
    flow = elements[-1]["Payload"]["Flow"]
    again = dict(flow[1]["Flow"][0], FlowID="FL_again")
    flow.insert(2, branch("QIDroute", 2, [again], "FL_second"))
    report = import_qsf(data)
    assert not report.in_page_conditions
    assert not any(d.feature == "DisplayLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    for route in ("Yes", "No"):
        start = survey.next_group()
        page = survey.next_group(start["group_name"], {"route": route})
        choice, = page["question_names"]
        other = next(q for q in survey.question_names if q.startswith("choice") and q != choice)
        for value in ("Yes", "No", None):
            answers = {"route": route, choice: value, other: "No" if value == "Yes" else "Yes"}
            after = survey.next_group(page["group_name"], answers)
            visible = (operator == "Selected") == (value == "Yes")
            assert after["question_names"][0].startswith("followup" if visible else "closing")


@pytest.mark.parametrize("variant", ["submitted", "same_page", "wrong_locator", "hidden"])
def test_in_page_flag_on_text_comparison_requires_an_earlier_visible_page(variant):
    data = local_display_source()
    elements = data["SurveyElements"]
    elements[1]["Payload"].update(QuestionType="TE", Selector="SL")
    for key in ("Choices", "ChoiceOrder"):
        elements[1]["Payload"].pop(key)
    logic = elements[2]["Payload"].pop("DisplayLogic")
    elements[2]["Payload"]["InPageDisplayLogic"] = dict(logic, inPage=True)
    locator = "q://QIDchoice/ChoiceTextEntryValue"
    logic["0"]["0"].update(
        Operator="EqualTo", ChoiceLocator=locator, RightOperand="BLUE", IgnoreCase=1,
        LeftOperand=locator if variant != "wrong_locator" else "q://QIDroute/ChoiceTextEntryValue",
    )
    if variant != "same_page":
        elements[-2]["Payload"][1]["BlockElements"].insert(1, {"Type": "Page Break"})
    if variant == "hidden":
        elements[1]["Payload"]["DisplayLogic"] = deepcopy(elements[-1]["Payload"]["Flow"][1]["BranchLogic"])
    report = import_qsf(data)
    assert not report.in_page_conditions
    assert any(d.feature == "DisplayLogic" for d in report.diagnostics) == (variant != "submitted")
    if variant == "submitted":
        survey = Survey.from_dict(report.survey.to_dict())
        start = survey.next_group()
        page = survey.next_group(start["group_name"], {"route": "Yes"})
        for value in ("Blue", "red", None):
            after = survey.next_group(page["group_name"], {"route": "Yes", "choice": value})
            assert after["question_names"] == (["followup"] if value == "Blue" else ["closing"])


@pytest.mark.parametrize("layout", ["fixed", "loop", "bad_order"])
def test_page_local_choice_inside_an_external_gate_preserves_the_gate_finding(layout):
    from edsl.surveys.in_page_conditions import is_visible

    data = local_display_source()
    elements = data["SurveyElements"]
    elements[2]["Payload"]["DisplayLogic"]["inPage"] = True
    block = elements[-2]["Payload"][1]
    if layout == "loop":
        block["Options"] = {"Looping": "Static"}
    if layout == "bad_order":
        block["Options"] = {"RandomizeQuestions": "invalid"}
    flow = elements[-1]["Payload"]["Flow"]
    flow[1] = {"Type": "Authenticator", "FlowID": "FL_auth", "Flow": flow[1]["Flow"]}
    report = import_qsf(data)
    assert any(d.feature == "Authenticator" for d in report.diagnostics)
    if layout == "fixed":
        condition = report.in_page_conditions["followup"]
        assert is_visible(condition, {"choice": "Yes"})
        assert not is_visible(condition, {"choice": "No"})
    else:
        assert any(d.feature == "DisplayLogic" for d in report.diagnostics)
        assert not report.in_page_conditions


@pytest.mark.parametrize("operator", ["Selected", "NotSelected"])
def test_display_on_later_block_checks_guard_on_earlier_choice(operator):
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = local_display_source()
    elements = data["SurveyElements"]
    entry, outer, end = elements[-1]["Payload"]["Flow"]
    elements[-1]["Payload"]["Flow"] = [entry, outer["Flow"][0], end]
    elements[1]["Payload"]["DisplayLogic"] = branch("QIDroute", 1, [], "unused")["BranchLogic"]
    elements[3]["Payload"]["DisplayLogic"] = elements[2]["Payload"].pop("DisplayLogic")
    elements[3]["Payload"]["DisplayLogic"]["0"]["0"]["Operator"] = operator
    report = import_qsf(data)
    assert not any(d.feature == "DisplayLogic" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    for route in ("Yes", "No"):
        for choice in ("Yes", "No", None):
            answers = {"route.answer": route, "choice.answer": choice}
            visible = route == "Yes" and ((choice == "Yes") == (operator == "Selected"))
            assert survey.rule_collection.skip_question_before_running(
                survey.question_names.index("closing"), answers,
            ) == (not visible)


def text_display_source(selector="FORM", operator="NotEmpty", field="7"):
    from tests.surveys.test_qsf_native_randomization import instrument
    from tests.surveys.test_qsf_stratified_allocation import branch

    data = instrument([("entry", "detail"), ("closing",)])
    form, detail = [e["Payload"] for e in data["SurveyElements"][:2]]
    locator = "q://QIDentry/ChoiceTextEntryValue"
    form["Selector"] = selector
    if selector == "FORM":
        form.update(Choices={"7": {"Display": "City"}, "2": {"Display": "Name"}},
                    ChoiceOrder=[2, 7])
        locator += "/" + field
    logic = branch("QIDentry", 1, [], "unused")["BranchLogic"]
    logic["0"]["0"].update(ChoiceLocator=locator, LeftOperand=locator, Operator=operator)
    if operator == "NotEmpty":
        detail["InPageDisplayLogic"] = dict(logic, inPage=True)
    else:
        logic["0"]["0"].update(RightOperand="BLUE", IgnoreCase=1)
        detail["DisplayLogic"] = logic
    return data


@pytest.mark.parametrize("selector", ["SL", "FORM"])
def test_live_text_presence_tracks_exact_field_and_reopens(selector):
    from edsl.surveys.in_page_conditions import is_visible

    report = import_qsf(text_display_source(selector))
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    source = survey.question_names[-3]
    assert survey[source].question_type == "free_text"
    condition = report.in_page_conditions["detail"]
    expected = {"source": source, "operator": "text_not_empty"}
    assert report.humanize_schema["survey"]["in_page_conditions"]["detail"] == expected
    for value in (None, "", " ", "0", "None", "Boston"):
        answers = {survey.question_names[0]: "other", source: value}
        assert is_visible(condition, answers) == bool(value)
        assert survey.next_question(source, answers).question_name == (
            "detail" if value else "closing"
        )


@pytest.mark.parametrize("field", ["9", "2/7", ""])
def test_unknown_form_field_cannot_reveal_detail(field):
    report = import_qsf(text_display_source(field=field))
    assert not report.in_page_conditions
    assert any(d.feature == "DisplayLogic" for d in report.diagnostics)


def test_ordinary_text_comparison_creates_submit_before_feedback():
    report = import_qsf(text_display_source("ML", "NotEqualTo"))
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    first = survey.next_group()
    assert first["question_names"] == ["entry"]
    for value in ("Blue", "red", ""):
        after = survey.next_group(first["group_name"], {"entry": value})
        assert after["question_names"] == (["closing"] if value == "Blue" else ["detail"])


def _legacy_page_test(negative=False):
    data = local_display_source()
    target = data["SurveyElements"][2]["Payload"]
    target.pop("DisplayLogic")
    action = "Is Not Selected" if negative else "Is Selected"
    test = dict(
        Type="Expression", LogicType="Question", QuestionID="QIDchoice",
        QuestionIDFromLocator="QIDchoice", LeftOperand="q://QIDchoice/SelectableChoice/2",
        Description=(
            '<span class="ConjDesc">If</span> <span class="QuestionDesc">choice</span> '
            '<span class="LeftOpDesc">No</span> '
            f'<span class="OpDesc">{action}</span> '
        ),
    )
    target["InPageDisplayLogic"] = {
        "Type": "BooleanExpression", "inPage": True, "0": {"Type": "If", "0": test}
    }
    return data, test


@pytest.mark.parametrize("negative", [False, True])
def test_legacy_editor_choice_is_recoverable_with_matching_ids_and_labels(negative, tmp_path):
    import json
    from tests.test_cli_qsf import invoke
    from edsl.surveys.in_page_conditions import is_visible

    data, test = _legacy_page_test(negative)
    report = import_qsf(data)
    assert "Operator" not in test and "ChoiceLocator" not in test
    condition = report.in_page_conditions["followup"]
    survey = Survey.from_dict(report.survey.to_dict())
    for answer in ("Yes", "No"):
        expected = (answer == "No") != negative
        assert is_visible(condition, {"choice": answer}) == expected
        reached = survey.next_question("choice", {"route": "Yes", "choice": answer})
        assert reached.question_name == ("followup" if expected else "closing")
    source = tmp_path / "legacy.qsf"
    source.write_text(json.dumps(data))
    result, env = invoke(source, tmp_path / "legacy.ep")
    assert result.exit_code == 0, result.output
    assert env["data"]["recovered_page_tests"] == [{
        "locator": test["LeftOperand"], "operator": "NotSelected" if negative else "Selected",
        "flow_id": "FL_1", "qid": "QIDfollowup",
    }]


@pytest.mark.parametrize("change", [
    {"QuestionIDFromLocator": "QIDwrong"}, {"LeftOperand": "q://QIDchoice/SelectableChoice/1"},
    {"RightOperand": "1"}, {"ChoiceLocator": "q://QIDchoice/SelectableChoice/2"},
    {"Description": "If choice No Is Selected"}, {"Operator": "Unknown"},
])
def test_incomplete_page_test_stays_under_review_when_ambiguous(change):
    data, test = _legacy_page_test()
    test.update(change)
    report = import_qsf(data)
    assert not report.in_page_conditions
    assert any(d.feature == "DisplayLogic" for d in report.diagnostics)
