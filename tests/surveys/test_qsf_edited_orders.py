"""Distinguish edits with independent evidence from ambiguous slot changes."""

from copy import deepcopy

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, set_options, shuffle


def edited():
    data = instrument([("left", "right"), ("end",)])
    layout = set_options(data, ["left", "right"])["Randomization"]["Advanced"]
    layout.update(TotalRandSubset=0)
    shuffle(data)
    return data, layout


def repairs(data):
    return [a["recovered_slots"] for a in import_qsf(data).assignments if a.get("recovered_slots")]


def test_deleted_fixed_slot_cannot_belong_to_another_block():
    data, layout = edited()
    layout["FixedOrder"].insert(1, "QID99")
    original = deepcopy(data)
    assert repairs(data) == [{"removed_fixed_id": "QID99"}]
    assert original == data
    survey = Survey.from_dict(import_qsf(data).as_survey(strict=True).to_dict())
    assert len({tuple(survey.draw_question_plan(order_seed=i)["order"]) for i in range(32)}) == 4
    data["SurveyElements"][-2]["Payload"].append(
        {"ID": "BL_unused", "BlockElements": [{"Type": "Question", "QuestionID": "QID99"}]}
    )
    assert not repairs(data)
    assert import_qsf(data).diagnostics


def test_replacement_requires_matching_unique_tag_and_full_shuffle():
    data, layout = edited()
    layout["RandomizeAll"][1] = "QID99"
    elements = data["SurveyElements"]
    old = instrument([("99",)])["SurveyElements"][0]
    elements.insert(0, old)
    elements[-2]["Payload"].append({"ID": "BL_deleted", "Type": "Trash", "BlockElements": [
        {"Type": "Question", "QuestionID": "QID99"},
    ]})
    assert not repairs(data)
    old["Payload"]["DataExportTag"] = "right"
    assert repairs(data) == [{"trashed_pool_id": "QID99", "replacement_id": "QIDright", "export_tag": "right"}]
    elements[3]["Payload"]["DataExportTag"] = "right"
    assert not repairs(data)


def test_tail_needs_agreeing_live_peer():
    groups = [(f"a{i}", f"b{i}", f"tail{i}") for i in range(3)]
    data = instrument(groups)
    for i, group in enumerate(groups):
        data["SurveyElements"][3*i+2]["Payload"].update(
            QuestionType="MC", Selector="SAVR", QuestionText="Check",
            Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}}, ChoiceOrder=[1, 2],
        )
        layout = set_options(data, group[:2], index=i)["Randomization"]["Advanced"]
        layout.update(TotalRandSubset=0, QuestionsPerPage="0")
        if i:
            layout["FixedOrder"].append(f"QIDtail{i}")
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    first, second, third = flow
    flow[:] = [first]
    assert not repairs(data)
    flow.append(second)
    assert repairs(data) == [{"appended_fixed_id": "QIDtail0", "witness_block": "BL_1"}]
    flow.append(third)
    layout["FixedOrder"].reverse()
    assert not repairs(data)


def test_empty_subset_placeholders_leave_the_complete_one_page_permutation():
    data, layout = edited()
    layout.update(QuestionsPerPage=0, TotalRandSubset=None)
    layout["FixedOrder"] = {"0": "{~SubSet~}", "2": "{~Randomized~}", "4": "{~Randomized~}"}
    original = deepcopy(data)
    assert repairs(data) == [{"empty_subset_slots": 1}]
    assert data == original
    survey = Survey.from_dict(import_qsf(data).as_survey(strict=True).to_dict())
    assert len({tuple(survey.draw_question_plan(order_seed=i)["order"]) for i in range(40)}) == 4
    for change in (dict(RandomSubSet=["QIDghost"]), dict(TotalRandSubset=1),
                   dict(QuestionsPerPage=2), dict(RandomizeAll=["QIDleft", "QIDghost"])):
        stale = deepcopy(data)
        stale["SurveyElements"][-2]["Payload"][0]["Options"]["Randomization"]["Advanced"].update(change)
        assert not repairs(stale)
        assert import_qsf(stale).diagnostics
