"""Survey.draw_question_plan: one respondent's questions and their order.

Humanize calls it once when a respondent starts and stores the result, then
passes ``order`` and ``unselected`` back into navigation on every page. The
runner draws with the same functions, so model runs and human surveys agree.
"""

import pytest

from edsl import QuestionFreeText, Survey
from edsl.runner.service import JobService
from edsl.runner.storage import InMemoryStorage
from edsl.surveys.base import EndOfSurvey
from edsl.surveys.question_plan import draw_order, draw_sample

NAMES = ["intro", "a1", "a2", "b1", "b2", "c1", "s1", "s2", "s3", "debrief"]
BLOCKS = {"A": ["a1", "a2"], "B": ["b1", "b2"], "C": ["c1"]}


def questionnaire(*names):
    return Survey(
        [QuestionFreeText(question_name=n, question_text=f"{n}?") for n in names]
    )


def standard():
    return questionnaire(*NAMES)


def blocks_in(order, blocks):
    firsts = {members[0]: name for name, members in blocks.items()}
    return [firsts[q] for q in order if q in firsts]


def test_a_survey_without_randomization_keeps_its_written_order():
    plan = standard().draw_question_plan(seed=1)
    assert plan == {
        "seed": 1,
        "order": NAMES,
        "sampled": [],
        "unselected": [],
        "block_order": {},
    }


def test_the_same_seed_gives_the_same_plan():
    survey = standard().randomize_block_order("sections", BLOCKS)
    survey.sample_questions(["s1", "s2", "s3"], 2)
    assert survey.draw_question_plan(seed=42) == survey.draw_question_plan(seed=42)


def test_different_seeds_give_different_plans():
    survey = standard().randomize_block_order("sections", BLOCKS)
    orders = {tuple(survey.draw_question_plan(seed=s)["order"]) for s in range(60)}
    assert len(orders) == 6


def test_without_a_seed_one_is_drawn_and_returned():
    survey = standard().randomize_block_order("sections", BLOCKS)
    plan = survey.draw_question_plan()
    assert isinstance(plan["seed"], int)
    assert survey.draw_question_plan(seed=plan["seed"]) == plan


def test_block_order_records_each_order_as_drawn():
    survey = standard().randomize_block_order("sections", BLOCKS)
    for seed in range(20):
        plan = survey.draw_question_plan(seed=seed)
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
    plans = [survey.draw_question_plan(seed=s) for s in range(30)]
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
        plan = survey.draw_question_plan(seed=seed)
        assert len(plan["sampled"]) == 2 and "s1" in plan["sampled"]
        assert len(plan["unselected"]) == 1
        assert plan["unselected"][0] not in plan["order"]
        assert sorted(plan["order"] + plan["unselected"]) == sorted(NAMES)


def test_shuffles_inside_blocks_are_drawn_too():
    survey = standard().randomize_question_order("A", BLOCKS["A"])
    pairs = {
        tuple(q for q in survey.draw_question_plan(seed=s)["order"] if q in BLOCKS["A"])
        for s in range(40)
    }
    assert pairs == {("a1", "a2"), ("a2", "a1")}


def test_a_plan_drives_navigation():
    survey = standard().randomize_block_order("sections", BLOCKS)
    survey.sample_questions(["s1", "s2", "s3"], 2)
    plan = survey.draw_question_plan(seed=3)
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


# ---------------------------------------------------------------------------
# The runner draws with the same functions
# ---------------------------------------------------------------------------


def test_the_runner_and_draw_order_agree_for_the_same_seed():
    survey = standard().randomize_block_order("sections", BLOCKS)
    survey.randomize_question_order("A", BLOCKS["A"])
    service = JobService(InMemoryStorage())
    for seed in range(20):
        runner_order, runner_seeds = service._realize_question_order(
            survey, survey.questions, {(0, 0, 0): seed}, (0, 0, 0)
        )
        order, block_seeds, _ = draw_order(survey.question_order, NAMES, seed)
        assert runner_order == order
        assert runner_seeds == block_seeds


def test_the_runner_and_draw_sample_agree_for_the_same_seed(monkeypatch):
    survey = standard().sample_questions(["s1", "s2", "s3"], 2)
    service = JobService(InMemoryStorage())
    for seed in range(20):
        monkeypatch.setattr("edsl.runner.service.random.getrandbits", lambda bits: seed)
        sampled, unselected, used = service._realize_question_sample(
            survey, survey.questions, {}, (0, 0, 0)
        )
        assert used == seed
        assert (sampled, unselected) == draw_sample(survey.question_sampling, seed)


@pytest.mark.parametrize("seed", [0, 1, 2**63])
def test_any_seed_gives_a_complete_order(seed):
    survey = standard().randomize_block_order("sections", BLOCKS)
    plan = survey.draw_question_plan(seed=seed)
    assert sorted(plan["order"]) == sorted(NAMES)
