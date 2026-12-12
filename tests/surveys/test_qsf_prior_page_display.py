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
