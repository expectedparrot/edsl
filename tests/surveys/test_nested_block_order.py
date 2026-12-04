"""Several block orders in one survey, including one nested inside another.

A survey can shuffle its sections, and also shuffle the pages inside one
section. Each call to randomize_block_order adds an order. An order's blocks
must sit inside a single block of another order, or apart from it entirely.

Each order has a name, given first, like a block in randomize_question_order:
randomize_block_order("sections", {...}). Results record every order the
respondent got in randomization.planned_block_order, as
{order name: blocks in order shown}.
"""

import pytest

from edsl import Model, QuestionFreeText, Results, Survey
from edsl.runner.service import JobService
from edsl.runner.storage import InMemoryStorage
from edsl.surveys.exceptions import SurveyError


NAMES = [
    "intro",
    "pick",
    "a_intro",
    "a_baseline",
    "theft1",
    "theft2",
    "drug1",
    "drug2",
    "assault1",
    "a_outro",
    "b1",
    "c1",
    "c2",
    "debrief",
]
SECTIONS = {
    "a": [
        "a_intro",
        "a_baseline",
        "theft1",
        "theft2",
        "drug1",
        "drug2",
        "assault1",
        "a_outro",
    ],
    "b": ["b1"],
    "c": ["c1", "c2"],
}
PROFILES = {
    "theft": ["theft1", "theft2"],
    "drug": ["drug1", "drug2"],
    "assault": ["assault1"],
}


def questionnaire(*names):
    return Survey(
        [QuestionFreeText(question_name=n, question_text=f"{n}?") for n in names]
    )


def standard():
    return questionnaire(*NAMES)


def nested(**profiles_options):
    survey = standard().randomize_block_order("sections", SECTIONS)
    return survey.randomize_block_order("profiles", PROFILES, **profiles_options)


def draws(survey, count):
    service = JobService(InMemoryStorage())
    return [
        service._realize_question_order(
            survey, survey.questions, {(0, 0, 0): seed}, (0, 0, 0)
        )[0]
        for seed in range(count)
    ]


def sequence(order, blocks):
    """The blocks of one order, in the order a question list shows them."""
    firsts = {questions[0]: name for name, questions in blocks.items()}
    return tuple(firsts[q] for q in order if q in firsts)


def run(survey, answers=None):
    answers = answers or {}
    canned = {n: answers.get(n, f"reply to {n}") for n in survey.question_names}
    return survey.by(Model("test", canned_response=canned)).run(
        n=1,
        cache=False,
        disable_remote_inference=True,
        disable_remote_cache=True,
        progress_bar=False,
    )[0]


# ---------------------------------------------------------------------------
# Naming and the saved form
# ---------------------------------------------------------------------------


def test_an_order_needs_a_name():
    with pytest.raises(TypeError):
        standard().randomize_block_order(SECTIONS)


def test_an_order_is_saved_under_its_name():
    survey = standard().randomize_block_order("sections", SECTIONS)
    assert survey.question_order["block_order"] == [
        {"name": "sections", "blocks": ["a", "b", "c"], "allowed_orders": None}
    ]


def test_a_nested_order_is_added_alongside_the_first():
    survey = nested()
    assert survey.question_order["block_order"] == [
        {"name": "sections", "blocks": ["a", "b", "c"], "allowed_orders": None},
        {
            "name": "profiles",
            "blocks": ["theft", "drug", "assault"],
            "allowed_orders": None,
        },
    ]


def test_the_inner_order_can_be_added_first():
    survey = standard().randomize_block_order("profiles", PROFILES)
    survey.randomize_block_order("sections", SECTIONS)
    assert [o["name"] for o in survey.question_order["block_order"]] == [
        "profiles",
        "sections",
    ]


def test_reusing_a_name_for_other_blocks_replaces_that_order():
    survey = standard().randomize_block_order("sections", SECTIONS)
    survey.randomize_block_order("sections", PROFILES)
    assert survey.question_order["block_order"] == [
        {"name": "sections", "blocks": ["theft", "drug", "assault"], "allowed_orders": None}
    ]


def test_calling_again_with_a_name_replaces_that_order_only():
    survey = nested(allowed_orders=None)
    survey.randomize_block_order(
        "profiles", PROFILES, allowed_orders=[["drug", "theft", "assault"]],
    )
    orders = {o["name"]: o for o in survey.question_order["block_order"]}
    assert orders["profiles"]["allowed_orders"] == [["drug", "theft", "assault"]]
    assert orders["sections"]["allowed_orders"] is None


def test_block_names_are_unique_across_orders():
    survey = standard().randomize_block_order("sections", SECTIONS)
    before = survey.question_order
    with pytest.raises(SurveyError, match="'a' is already"):
        survey.randomize_block_order(
            "profiles", {"a": PROFILES["theft"], "drug": PROFILES["drug"]},
        )
    assert survey.question_order == before


# ---------------------------------------------------------------------------
# Where a second order may sit
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "blocks",
    [
        {"m": ["a_outro"], "n": ["b1"]},  # spans blocks a and b
        {"m": ["pick"], "n": ["a_intro"]},  # spans the fixed start and block a
        {"m": ["c2"], "n": ["debrief"]},  # spans block c and the fixed end
    ],
)
def test_an_order_that_crosses_a_block_boundary_is_refused(blocks):
    survey = standard().randomize_block_order("sections", SECTIONS)
    before = survey.question_order
    with pytest.raises(SurveyError, match="inside one block"):
        survey.randomize_block_order("bad", blocks)
    assert survey.question_order == before


def test_an_order_that_crosses_an_inner_block_boundary_is_refused():
    survey = nested()
    with pytest.raises(SurveyError, match="inside one block"):
        survey.randomize_block_order(
            "bad", {"m": ["theft2"], "n": ["drug1"]},
        )


def test_orders_can_nest_more_than_two_levels():
    survey = nested()
    survey.randomize_block_order(
        "theft_items", {"theft_a": ["theft1"], "theft_b": ["theft2"]},
    )
    orders = draws(survey, 400)
    assert {sequence(o, {"theft_a": ["theft1"], "theft_b": ["theft2"]}) for o in orders} == {
        ("theft_a", "theft_b"),
        ("theft_b", "theft_a"),
    }


def test_two_separate_regions_each_shuffle_on_their_own():
    names = ["intro", "x1", "y1", "middle", "p1", "q1", "debrief"]
    survey = questionnaire(*names)
    survey.randomize_block_order("first", {"X": ["x1"], "Y": ["y1"]})
    survey.randomize_block_order("second", {"P": ["p1"], "Q": ["q1"]})
    pairs = set()
    for order in draws(survey, 200):
        assert order[0] == "intro" and order[3] == "middle" and order[-1] == "debrief"
        assert set(order[1:3]) == {"x1", "y1"}
        assert set(order[4:6]) == {"p1", "q1"}
        pairs.add((tuple(order[1:3]), tuple(order[4:6])))
    assert len(pairs) == 4


def test_a_block_holding_a_nested_order_cannot_also_be_shuffled_inside():
    survey = nested()
    with pytest.raises(SurveyError, match="contains order 'profiles'"):
        survey.randomize_question_order("a", SECTIONS["a"])


def test_an_inner_block_can_be_shuffled_inside():
    survey = nested().randomize_question_order("theft", PROFILES["theft"])
    assert {
        tuple(q for q in order if q in PROFILES["theft"]) for order in draws(survey, 200)
    } == {("theft1", "theft2"), ("theft2", "theft1")}


# ---------------------------------------------------------------------------
# Drawing orders
# ---------------------------------------------------------------------------


def test_sections_and_profiles_are_drawn_independently_and_stay_together():
    section_orders, profile_orders, pairs = set(), set(), set()
    for order in draws(nested(), 2000):
        assert order[:2] == ["intro", "pick"] and order[-1] == "debrief"
        start = order.index("a_intro")
        a = order[start : start + len(SECTIONS["a"])]
        assert set(a) == set(SECTIONS["a"])
        assert a[1] == "a_baseline" and a[-1] == "a_outro"
        for page in PROFILES.values():
            first = order.index(page[0])
            assert order[first : first + len(page)] == page
        sections, profiles = sequence(order, SECTIONS), sequence(order, PROFILES)
        section_orders.add(sections)
        profile_orders.add(profiles)
        pairs.add((sections, profiles))
    assert len(section_orders) == 6
    assert len(profile_orders) == 6
    assert len(pairs) == 36


def test_allowed_orders_apply_to_their_own_level():
    survey = nested(allowed_orders=[["drug", "theft", "assault"]])
    orders = draws(survey, 200)
    assert {sequence(o, PROFILES) for o in orders} == {("drug", "theft", "assault")}
    assert len({sequence(o, SECTIONS) for o in orders}) == 6


# ---------------------------------------------------------------------------
# Dependencies and rules across levels
# ---------------------------------------------------------------------------


def test_memory_into_another_section_is_refused():
    survey = standard().add_targeted_memory("c1", "a_intro")
    with pytest.raises(SurveyError, match="'c1' depends on 'a_intro'"):
        survey.randomize_block_order("sections", SECTIONS)


def test_a_profile_may_depend_on_the_fixed_baseline_before_it():
    survey = standard().add_targeted_memory("drug1", "a_baseline")
    survey.randomize_block_order("sections", SECTIONS)
    survey.randomize_block_order("profiles", PROFILES)


def test_a_profile_may_not_depend_on_another_shuffled_profile():
    survey = standard().add_targeted_memory("drug1", "theft1")
    survey.randomize_block_order("sections", SECTIONS)
    with pytest.raises(SurveyError, match="'drug1' depends on 'theft1'"):
        survey.randomize_block_order("profiles", PROFILES)
    survey.randomize_block_order(
        "profiles", PROFILES, allowed_orders=[["theft", "drug", "assault"], ["theft", "assault", "drug"]],
    )


def test_skip_rule_reading_a_question_before_all_sections_is_accepted():
    survey = standard().add_skip_rule("drug2", "{{ pick.answer }} != 'drug'")
    survey.randomize_block_order("sections", SECTIONS)
    survey.randomize_block_order("profiles", PROFILES)


def test_skip_rule_reading_another_profile_is_refused():
    survey = nested()
    with pytest.raises(SurveyError, match="'drug1' is skipped based on 'theft1'"):
        survey.add_skip_rule("drug1", "{{ theft1.answer }} == 'x'")
    assert survey.rule_collection.non_default_rules == []


def test_jump_over_the_whole_inner_region_is_accepted():
    survey = nested().add_rule("a_baseline", "{{ a_baseline.answer }} == 'x'", "a_outro")
    assert len(survey.rule_collection.non_default_rules) == 1


@pytest.mark.parametrize(
    "source, target",
    [
        ("theft1", "drug1"),  # between two profiles
        ("a_baseline", "drug1"),  # into the middle of the profiles
        ("a_baseline", "c1"),  # out of section a into section c
    ],
)
def test_jump_that_passes_over_different_questions_is_refused(source, target):
    survey = nested()
    with pytest.raises(SurveyError, match=f"'{source}' jumps to '{target}'"):
        survey.add_rule(source, f"{{{{ {source}.answer }}}} == 'x'", target)


# ---------------------------------------------------------------------------
# Clearing, editing and saving
# ---------------------------------------------------------------------------


def test_clearing_one_order_keeps_the_others():
    survey = nested().clear_block_order("profiles")
    assert [o["name"] for o in survey.question_order["block_order"]] == ["sections"]


def test_clearing_without_a_name_removes_every_order():
    survey = nested().randomize_question_order("theft", PROFILES["theft"])
    survey.clear_block_order()
    assert "block_order" not in survey.question_order
    assert survey.question_order["blocks"] == [
        {"name": "theft", "questions": PROFILES["theft"], "method": "permute"}
    ]


def test_clearing_an_unknown_order_is_refused():
    with pytest.raises(SurveyError, match="'missing'"):
        nested().clear_block_order("missing")


def test_nested_orders_survive_a_round_trip(tmp_path):
    survey = nested(allowed_orders=[["drug", "theft", "assault"]])
    assert Survey.from_dict(survey.to_dict()).question_order == survey.question_order
    assert Survey.from_jsonl(survey.to_jsonl()).question_order == survey.question_order
    path = tmp_path / "survey.ep"
    survey.git.save(path, sync_coop=False)
    assert Survey.git.load(path, sync_coop=False).question_order == survey.question_order


def test_a_subset_with_only_part_of_an_order_is_refused():
    with pytest.raises(SurveyError, match="only part"):
        nested().subset(*SECTIONS["a"])


def test_renaming_a_question_in_an_inner_block():
    renamed = nested().rename({"drug1": "drug_first"})
    blocks = {b["name"]: b["questions"] for b in renamed.question_order["blocks"]}
    assert blocks["drug"] == ["drug_first", "drug2"]
    assert "drug_first" in blocks["a"]


def test_combining_surveys_keeps_both_orders():
    first = questionnaire("x1", "y1").randomize_block_order(
        "first", {"X": ["x1"], "Y": ["y1"]},
    )
    second = questionnaire("p1", "q1").randomize_block_order(
        "second", {"P": ["p1"], "Q": ["q1"]},
    )
    combined = first + second
    assert [o["name"] for o in combined.question_order["block_order"]] == [
        "first",
        "second",
    ]


def test_combining_surveys_whose_orders_share_a_name_is_refused():
    first = questionnaire("x1", "y1").randomize_block_order(
        "pages", {"X": ["x1"], "Y": ["y1"]}
    )
    second = questionnaire("p1", "q1").randomize_block_order(
        "pages", {"P": ["p1"], "Q": ["q1"]}
    )
    with pytest.raises(Exception, match="'pages'"):
        first + second


# ---------------------------------------------------------------------------
# Running interviews
# ---------------------------------------------------------------------------


def test_results_record_every_order_as_a_mapping(tmp_path):
    survey = standard().randomize_block_order(
        "sections", SECTIONS, allowed_orders=[["c", "a", "b"]],
    )
    survey.randomize_block_order(
        "profiles", PROFILES, allowed_orders=[["drug", "assault", "theft"]],
    )
    result = run(survey)
    record = result["randomization"]
    assert record["planned_block_order"] == {
        "sections": ["c", "a", "b"],
        "profiles": ["drug", "assault", "theft"],
    }
    expected = [
        "intro", "pick",
        "c1", "c2",
        "a_intro", "a_baseline", "drug1", "drug2", "assault1", "theft1", "theft2", "a_outro",
        "b1",
        "debrief",
    ]  # fmt: skip
    assert record["planned_question_order"] == expected
    assert record["exposure_order"] == expected
    assert result.answer == {n: f"reply to {n}" for n in NAMES}

    results = Results([result])
    path = tmp_path / "results.ep"
    results.git.save(path)
    reopened = Results.git.load(path)
    assert reopened[0]["randomization"]["planned_block_order"] == record["planned_block_order"]


def test_a_single_order_is_still_recorded_as_a_mapping():
    survey = standard().randomize_block_order(
        "sections", SECTIONS, allowed_orders=[["b", "c", "a"]]
    )
    assert run(survey)["randomization"]["planned_block_order"] == {
        "sections": ["b", "c", "a"]
    }


def test_follow_up_appears_only_on_the_picked_profile_in_any_order():
    survey = standard()
    survey.add_skip_rule("theft2", "{{ pick.answer }} != 'theft'")
    survey.add_skip_rule("drug2", "{{ pick.answer }} != 'drug'")
    survey.randomize_block_order("sections", SECTIONS, allowed_orders=[["b", "a", "c"]])
    survey.randomize_block_order(
        "profiles", PROFILES, allowed_orders=[["assault", "drug", "theft"]],
    )
    shown = run(survey, {"pick": "drug"})["randomization"]["exposure_order"]
    assert shown == [
        "intro", "pick",
        "b1",
        "a_intro", "a_baseline", "assault1", "drug1", "drug2", "theft1", "a_outro",
        "c1", "c2",
        "debrief",
    ]  # fmt: skip


def test_stop_rule_inside_a_profile_ends_the_interview_in_the_respondents_order():
    survey = standard().add_stop_rule("drug1", "{{ drug1.answer }} == 'No'")
    survey.randomize_block_order("sections", SECTIONS, allowed_orders=[["a", "c", "b"]])
    survey.randomize_block_order(
        "profiles", PROFILES, allowed_orders=[["drug", "theft", "assault"]],
    )
    shown = run(survey, {"drug1": "No"})["randomization"]["exposure_order"]
    assert shown == ["intro", "pick", "a_intro", "a_baseline", "drug1"]
