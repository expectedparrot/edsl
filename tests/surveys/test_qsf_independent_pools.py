"""Advanced question pools retain their own slots on saved, timed pages."""

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_page_timers import shuffled_prompts_page


def two_pools(even=True):
    data, block, layout = shuffled_prompts_page()
    block["Options"]["Randomization"]["EvenPresentation"] = even
    layout.update(
        RandomSubSet=["QIDintro", "QIDoutro"],
        TotalRandSubset=2,
        FixedOrder=[
            "{~Randomized~}",
            "{~Randomized~}",
            "QID3",
            "{~SubSet~}",
            "{~SubSet~}",
        ],
    )
    return data, layout


@pytest.mark.parametrize("even", [True, False, "true"])
def test_separate_permutations_with_one_timer(tmp_path, even):
    data, _ = two_pools(even)
    report = import_qsf(data)
    (timer,) = report.humanize_schema["survey"]["page_timers"]
    path = tmp_path / "pools.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    assert len(survey.question_order["blocks"]) == 2
    seen = set()
    for seed in range(24):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        page = survey.next_group(order=order)
        assert page["group_name"] == timer["page"]["group"]
        assert page["question_names"] == order[:4]
        assert set(order[:2]) == {"a", "b"}
        assert set(order[2:4]) == {"intro", "outro"}
        assert order[4:] == ["next_page"]
        seen.add(tuple(order))
    assert len(seen) == 4


@pytest.mark.parametrize(
    "case", ["overlap", "partial", "interleaved", "missing", "hidden"]
)
def test_invalid_or_partial_second_draw_cannot_activate_the_first(case):
    data, layout = two_pools()
    if case == "overlap":
        layout["RandomSubSet"][1] = "QIDa"
    elif case == "partial":
        layout["TotalRandSubset"] = 1
        layout["FixedOrder"].pop()
    elif case == "interleaved":
        slots = layout["FixedOrder"]
        slots[1], slots[3] = slots[3], slots[1]
    elif case == "missing":
        layout["FixedOrder"].pop()
    else:
        layout["Undisplayed"] = ["QIDoutro"]
    report = import_qsf(data, allocation_scope="test")
    assert not report.survey.question_order["blocks"]
    assert not report.assignments
    assert "reason" in report.page_timers[0]


def test_full_even_subset_needs_no_shared_counter():
    data, block, layout = shuffled_prompts_page()
    block["Options"]["Randomization"]["EvenPresentation"] = True
    layout.update(
        RandomSubSet=layout.pop("RandomizeAll"),
        TotalRandSubset=2,
        FixedOrder=["QIDintro", "{~SubSet~}", "QID3", "{~SubSet~}", "QIDoutro"],
    )
    report = import_qsf(data)
    (plan,) = report.assignments
    assert plan["kind"] == "question_order"
    assert plan["questions"] == ["a", "b"]
    assert "timer" in report.page_timers[0]


@pytest.mark.parametrize(
    "case", ["appended", "middle", "excluded", "missing_prompt", "page_size"]
)
def test_only_an_unambiguous_appended_timer_can_be_outside_the_slots(case):
    data, block, layout = shuffled_prompts_page()
    elements = block["BlockElements"]
    if case != "middle":
        elements.append(elements.pop(2))
    layout["FixedOrder"].remove("QID3")
    if case == "excluded":
        layout["Undisplayed"] = ["QID3"]
    elif case == "missing_prompt":
        layout["FixedOrder"].pop()
    elif case == "page_size":
        layout["QuestionsPerPage"] = 2
    report = import_qsf(data)
    if case == "appended":
        assert report.assignments[0]["questions"] == ["a", "b"]
        assert "timer" in report.page_timers[0]
        assert "QID3" not in layout["FixedOrder"]
    else:
        assert "reason" in report.page_timers[0]


@pytest.mark.parametrize("fixed", [False, True])
def test_resolved_layout_replaces_auto_pagination_only_in_its_block(fixed):
    data, _, layout = shuffled_prompts_page()
    if fixed:
        layout.update(
            RandomizeAll=[], FixedOrder=["QIDintro", "QIDa", "QID3", "QIDb", "QIDoutro"]
        )
    elements = data["SurveyElements"]
    elements.append({"Element": "SO", "Payload": {"QuestionsPerPage": "1"}})
    following = next(e["Payload"] for e in elements if e["Element"] == "BL")[1]
    following["BlockElements"].append({"Type": "Question", "QuestionID": "QIDlast"})
    elements.append(
        {
            "Element": "SQ",
            "PrimaryAttribute": "QIDlast",
            "Payload": {
                "QuestionID": "QIDlast",
                "DataExportTag": "last",
                "QuestionType": "TE",
                "Selector": "SL",
                "QuestionText": "Last",
            },
        }
    )
    report = import_qsf(data)
    group = report.page_timers[0]["timer"]["page"]["group"]
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey.question_groups[group] == (0, 3)
    assert set(survey.question_groups.values()) == {(0, 3), (4, 4), (5, 5)}
