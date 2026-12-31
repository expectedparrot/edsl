from random import Random
from types import SimpleNamespace

import pytest

from edsl import Model, QuestionLinearScale, QuestionMatrix, Survey
from edsl.surveys.option_draw import (
    draw_deferred_options,
    draw_option_permutations,
    present_scale,
    replay_option_draw,
    replay_row_draw,
    scale_direction,
)

SCALE = [1, 2, 3, 4, 5]
ROWS = ["Price", "Quality", "Speed", "None of these"]


def test_choice_draws_share_the_callers_generator_in_question_order():
    fixed = SimpleNamespace(
        question_name="fixed", question_options=ROWS,
        to_dict=lambda: {"question_options": ROWS},
    )
    piped = SimpleNamespace(
        question_name="piped", question_options="{{ earlier.answer }}",
        to_dict=lambda: {"question_options": "{{ earlier.answer }}"},
    )
    sample = SimpleNamespace(question_name="sample", question_options=ROWS)
    questions = [fixed, piped, sample]
    names = ["fixed", "piped"]
    pins = {"fixed": [ROWS[-1]]}
    rng = Random(42)
    expected = Random(42)
    draws = draw_option_permutations(questions, names, pins, rng=rng)
    assert set(draws) == {"fixed"}
    seed, order = draws["fixed"]
    assert seed == expected.getrandbits(64)
    assert order == replay_option_draw(
        "fixed", ROWS, {"seed": seed, "pin_options": pins["fixed"]}
    )
    assert order[-1] == ROWS[-1]
    assert draw_deferred_options(questions, names, {"sample": 2}, pins, rng=rng) == {
        "piped": {"seed": expected.getrandbits(64), "pin_options": []},
        "sample": {"seed": expected.getrandbits(64), "pin_options": [], "sample_size": 2},
    }


@pytest.mark.parametrize("seed,direction", [(0, "reverse"), (1, "forward")])
def test_a_scale_seed_always_draws_the_same_direction(seed, direction):
    # Recorded seeds must keep reproducing what respondents saw.
    assert scale_direction(seed) == direction


def test_a_row_seed_always_draws_the_same_order():
    # Recorded seeds must keep reproducing what respondents saw.
    assert replay_row_draw(ROWS, ["None of these"], 3) == [
        "Price",
        "Speed",
        "Quality",
        "None of these",
    ]
    assert ROWS == ["Price", "Quality", "Speed", "None of these"]


def test_recorded_seeds_reproduce_each_interviews_scale_and_rows():
    survey = Survey(
        [
            QuestionLinearScale(
                question_name="rating",
                question_text="Rate it.",
                question_options=SCALE,
            ),
            QuestionMatrix(
                question_name="grid",
                question_text="Rate each.",
                question_items=ROWS,
                question_options=["Low", "High"],
                randomize_items=True,
                items_to_pin=["None of these"],
            ),
        ]
    ).randomize_scale_direction("rating")
    answers = {"rating": "1", "grid": '{"0": 0, "1": 0, "2": 0, "3": 0}'}

    results = survey.by(Model("test", canned_response=answers)).run(
        n=8,
        disable_remote_inference=True,
        disable_remote_cache=True,
        cache=False,
        stop_on_exception=True,
    )

    assert len(results) == 8
    for result in results:
        draw = result["randomization"]
        direction = scale_direction(draw["scale_direction_seeds"]["rating"])
        assert draw["scale_directions"]["rating"] == direction
        assert draw["option_orders"]["rating"] == present_scale(SCALE, direction)
        assert draw["matrix_row_orders"]["grid"] == replay_row_draw(
            ROWS, ["None of these"], draw["matrix_row_seeds"]["grid"]
        )
