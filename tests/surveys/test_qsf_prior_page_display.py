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


@pytest.mark.parametrize(
    "variant",
    [
        "same_page",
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
    if variant == "same_page":
        elements.pop(1)
    elif variant == "unanchored":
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


@pytest.mark.parametrize(
    "change",
    [
        {"Operator": "NotSelected"},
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
