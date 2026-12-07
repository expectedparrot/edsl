"""Survey.draw_question_plan: one respondent's questions and their order.

The runner calls it once per respondent and Humanize once per attempt, so model runs
and human surveys draw, seed and record the same way. A plan has two independent
seeds: one for sampling, and a root seed for the order. The root seed draws every
block order and derives the seed of each block shuffled inside
(``question_order_seeds``), so it replays the whole order.
"""

import random

import pytest

from edsl import Model, QuestionFreeText, Survey
from edsl.surveys.base import EndOfSurvey
from edsl.surveys.question_plan import draw_order, draw_sample

NAMES = ["intro", "a1", "a2", "b1", "b2", "c1", "s1", "s2", "s3", "debrief"]
BLOCKS = {"A": ["a1", "a2"], "B": ["b1", "b2"], "C": ["c1"]}
KEYS = {
    "order",
    "sampled",
    "unselected",
    "block_order",
    "sampling_seed",
    "question_order_root_seed",
    "question_order_seeds",
}


def questionnaire(*names):
    return Survey(
        [QuestionFreeText(question_name=n, question_text=f"{n}?") for n in names]
    )


def standard():
    return questionnaire(*NAMES)


def everything():
    survey = standard().randomize_block_order("sections", BLOCKS)
    survey.randomize_question_order("A", BLOCKS["A"])
    survey.sample_questions(["s1", "s2", "s3"], 2)
    return survey


def blocks_in(order, blocks):
    firsts = {members[0]: name for name, members in blocks.items()}
    return [firsts[q] for q in order if q in firsts]


def replay(survey, plan):
    return survey.draw_question_plan(
        sampling_seed=plan["sampling_seed"],
        order_seed=plan["question_order_root_seed"],
    )


# The plan


def test_a_survey_without_randomization_keeps_its_written_order():
    assert standard().draw_question_plan() == {
        "order": NAMES,
        "sampled": [],
        "unselected": [],
        "block_order": {},
        "sampling_seed": None,
        "question_order_root_seed": None,
        "question_order_seeds": {},
    }


def test_a_plan_has_exactly_these_keys():
    assert set(everything().draw_question_plan()) == KEYS


def test_the_same_seeds_give_the_same_plan():
    survey = everything()
    assert survey.draw_question_plan(
        sampling_seed=1, order_seed=2
    ) == survey.draw_question_plan(sampling_seed=1, order_seed=2)


def test_the_seeds_are_independent():
    # Changing the order seed never changes the sample, and the reverse.
    survey = everything()
    plans = [survey.draw_question_plan(sampling_seed=7, order_seed=s) for s in range(30)]
    assert len({tuple(p["sampled"]) for p in plans}) == 1
    assert len({tuple(p["order"]) for p in plans}) > 1
    plans = [survey.draw_question_plan(sampling_seed=s, order_seed=7) for s in range(30)]
    assert len({tuple(p["sampled"]) for p in plans}) > 1
    assert len({tuple(p["block_order"]["sections"]) for p in plans}) == 1


def test_without_seeds_fresh_ones_are_drawn_and_returned():
    survey = everything()
    plan = survey.draw_question_plan()
    assert isinstance(plan["sampling_seed"], int)
    assert isinstance(plan["question_order_root_seed"], int)
    assert replay(survey, plan) == plan


def test_a_given_seed_is_kept_and_the_other_is_drawn():
    plan = everything().draw_question_plan(sampling_seed=3)
    assert plan["sampling_seed"] == 3
    assert isinstance(plan["question_order_root_seed"], int)


def test_a_seed_is_none_when_its_draw_isnt_made():
    sampled_only = standard().sample_questions(["s1", "s2", "s3"], 2)
    plan = sampled_only.draw_question_plan()
    assert plan["question_order_root_seed"] is None
    assert plan["question_order_seeds"] == {}

    ordered_only = standard().randomize_block_order("sections", BLOCKS)
    assert ordered_only.draw_question_plan()["sampling_seed"] is None


def test_the_sampling_seed_comes_from_the_global_generator():
    # As the runner draws it: random.seed() before a run makes sampling repeatable.
    survey = standard().sample_questions(["s1", "s2", "s3"], 2)
    random.seed(5)
    first = survey.draw_question_plan()["sampling_seed"]
    random.seed(5)
    assert survey.draw_question_plan()["sampling_seed"] == first


def test_a_block_order_seed_ignores_the_global_generator():
    # Survey.draw() can reseed the global generator, so block orders take a fresh
    # seed every time, as in the runner.
    survey = standard().randomize_block_order("sections", BLOCKS)
    random.seed(5)
    first = survey.draw_question_plan()["question_order_root_seed"]
    random.seed(5)
    assert survey.draw_question_plan()["question_order_root_seed"] != first


def test_a_shuffle_only_order_seed_comes_from_the_global_generator():
    survey = standard().randomize_question_order("A", BLOCKS["A"])
    random.seed(5)
    first = survey.draw_question_plan()["question_order_root_seed"]
    random.seed(5)
    assert survey.draw_question_plan()["question_order_root_seed"] == first


# What each seed replays


def test_the_sampling_seed_replays_the_sample():
    survey = everything()
    for _ in range(20):
        plan = survey.draw_question_plan()
        assert draw_sample(survey.question_sampling, plan["sampling_seed"]) == (
            plan["sampled"],
            plan["unselected"],
        )


def test_the_root_seed_replays_the_whole_order():
    survey = everything()
    for _ in range(20):
        plan = survey.draw_question_plan()
        asked = [n for n in NAMES if n not in plan["unselected"]]
        order, block_seeds, drawn = draw_order(
            survey.question_order, asked, plan["question_order_root_seed"]
        )
        assert order == plan["order"]
        assert drawn == plan["block_order"]
        assert block_seeds == plan["question_order_seeds"]


def test_each_block_seed_replays_its_shuffle():
    survey = standard().randomize_question_order("A", BLOCKS["A"])
    for _ in range(20):
        plan = survey.draw_question_plan()
        shown = [q for q in plan["order"] if q in BLOCKS["A"]]
        expected = list(BLOCKS["A"])
        random.Random(plan["question_order_seeds"]["A"]).shuffle(expected)
        assert shown == expected


# What gets drawn


def test_different_order_seeds_give_every_block_order():
    survey = standard().randomize_block_order("sections", BLOCKS)
    orders = {
        tuple(survey.draw_question_plan(order_seed=s)["order"]) for s in range(60)
    }
    assert len(orders) == 6


def test_block_order_records_each_order_as_drawn():
    survey = standard().randomize_block_order("sections", BLOCKS)
    for seed in range(20):
        plan = survey.draw_question_plan(order_seed=seed)
        assert plan["block_order"] == {"sections": blocks_in(plan["order"], BLOCKS)}


def test_nested_orders_are_all_recorded_and_respect_allowed_orders():
    names = ["intro", "x1", "y1", "z1", "b1", "debrief"]
    survey = questionnaire(*names)
    survey.randomize_block_order("sections", {"A": ["x1", "y1", "z1"], "B": ["b1"]})
    survey.randomize_block_order(
        "pages",
        {"X": ["x1"], "Y": ["y1"], "Z": ["z1"]},
        allowed_orders=[["Z", "Y", "X"]],
    )
    plans = [survey.draw_question_plan(order_seed=s) for s in range(30)]
    assert {tuple(p["block_order"]["pages"]) for p in plans} == {("Z", "Y", "X")}
    assert {tuple(p["block_order"]["sections"]) for p in plans} == {
        ("A", "B"),
        ("B", "A"),
    }
    for plan in plans:
        assert plan["order"][0] == "intro" and plan["order"][-1] == "debrief"
        start = plan["order"].index("z1")
        assert plan["order"][start : start + 3] == ["z1", "y1", "x1"]


def test_sampling_leaves_questions_out_of_the_order():
    survey = standard().sample_questions(["s1", "s2", "s3"], 2, required_questions=["s1"])
    for seed in range(20):
        plan = survey.draw_question_plan(sampling_seed=seed)
        assert len(plan["sampled"]) == 2 and "s1" in plan["sampled"]
        assert len(plan["unselected"]) == 1
        assert plan["unselected"][0] not in plan["order"]
        assert sorted(plan["order"] + plan["unselected"]) == sorted(NAMES)


def test_shuffles_inside_blocks_are_drawn_too():
    survey = standard().randomize_question_order("A", BLOCKS["A"])
    pairs = {
        tuple(
            q
            for q in survey.draw_question_plan(order_seed=s)["order"]
            if q in BLOCKS["A"]
        )
        for s in range(40)
    }
    assert pairs == {("a1", "a2"), ("a2", "a1")}


@pytest.mark.parametrize("seed", [0, 1, 2**63])
def test_any_seed_gives_a_complete_order(seed):
    plan = everything().draw_question_plan(sampling_seed=seed, order_seed=seed)
    assert sorted(plan["order"] + plan["unselected"]) == sorted(NAMES)


def test_a_plan_drives_navigation():
    survey = everything()
    plan = survey.draw_question_plan()
    shown, context = [], {}
    item = survey.next_question_with_instructions(
        None, context, order=plan["order"], unselected=plan["unselected"]
    )
    while item is not EndOfSurvey:
        shown.append(item.question_name)
        context[f"{item.question_name}.answer"] = "ok"
        item = survey.next_question_with_instructions(
            item, context, order=plan["order"], unselected=plan["unselected"]
        )
    assert shown == plan["order"]


# The runner draws with draw_question_plan and records its seeds


def run(survey, n=6, models=1):
    # Distinct replies, so the models are distinct models.
    chosen = [
        Model("test", canned_response={n: f"ok {i}" for n in survey.question_names})
        for i in range(models)
    ]
    return survey.by(*chosen).run(
        n=n,
        cache=False,
        disable_remote_inference=True,
        disable_remote_cache=True,
        progress_bar=False,
    )


def test_each_result_records_the_seeds_that_replay_its_plan():
    survey = everything()
    for result in run(survey):
        record = result["randomization"]
        plan = survey.draw_question_plan(
            sampling_seed=record["sampling_seed"],
            order_seed=record["question_order_root_seed"],
        )
        assert plan["order"] == record["planned_question_order"]
        assert plan["block_order"] == record["planned_block_order"]
        assert plan["sampled"] == record["sampled_questions"]
        assert plan["unselected"] == record["unselected_questions"]
        assert plan["question_order_seeds"] == record["question_order_seeds"]


def test_a_survey_without_order_records_no_root_seed():
    survey = standard().sample_questions(["s1", "s2", "s3"], 2)
    for result in run(survey, n=2):
        assert result["randomization"].get("question_order_root_seed") is None


def test_every_model_for_one_respondent_gets_the_same_plan():
    survey = everything()
    results = run(survey, n=1, models=2)
    first, second = (result["randomization"] for result in results)
    for key in (
        "sampling_seed",
        "question_order_root_seed",
        "planned_question_order",
        "planned_block_order",
    ):
        assert first[key] == second[key]
