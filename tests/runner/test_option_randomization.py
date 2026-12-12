import random

import pytest

from edsl import Agent, Model, QuestionMultipleChoice, Survey
from edsl.runner.models import InterviewDefinition
from edsl.surveys.option_draw import replay_option_draw


@pytest.mark.parametrize(
    "pins, expected",
    [
        (["Other"], ["Beta", "Fixed", "Alpha", "Other"]),
        (["Fixed", "Other"], ["Beta", "Fixed", "Alpha", "Other"]),
        (["Alpha", "Fixed", "Beta", "Other"], ["Alpha", "Fixed", "Beta", "Other"]),
        ([], ["Other", "Beta", "Fixed", "Alpha"]),
    ],
)
def test_runner_pins_match_prompts_and_translated_answers(monkeypatch, pins, expected):
    # Force a non-identity permutation without relying on random draws differing.
    monkeypatch.setattr(
        random.Random, "sample", lambda self, population, k: list(reversed(population))
    )
    prompts = []

    def first_option(user_prompt, system_prompt, files_list):
        prompts.append(user_prompt)
        return "0"

    original = ["Alpha", "Fixed", "Beta", "Other"]
    question = QuestionMultipleChoice(
        question_name="pick",
        question_text="Pick one.",
        question_options=original,
        use_code=True,
    )
    survey = Survey(
        [question],
        questions_to_randomize=["pick"],
        options_to_pin={"pick": pins},
    )
    results = survey.by(Model("test", func=first_option)).run(
        n=2,
        disable_remote_inference=True,
        disable_remote_cache=True,
        cache=False,
        stop_on_exception=True,
    )

    assert results.select("question_options.pick").to_list() == [expected, expected]
    assert results.select("answer.pick").to_list() == [expected[0], expected[0]]
    assert len(prompts) == 2
    for prompt in prompts:
        positions = [prompt.index(option) for option in expected]
        assert positions == sorted(positions)
    assert question.question_options == original


def test_direct_answer_receives_the_recorded_permutation(monkeypatch):
    monkeypatch.setattr(
        random.Random, "sample", lambda self, population, k: list(reversed(population))
    )
    seen = []

    def answer_question_directly(self, question, scenario):
        seen.append(list(question.question_options))
        answer = question.question_options[0]
        question.question_options.reverse()  # Must not mutate another interview.
        return answer

    agent = Agent()
    agent.add_direct_question_answering_method(answer_question_directly)
    question = QuestionMultipleChoice(
        question_name="pick",
        question_text="Pick one.",
        question_options=["Alpha", "Beta", "Other"],
    )
    survey = Survey(
        [question],
        questions_to_randomize=["pick"],
        options_to_pin={"pick": ["Other"]},
    )
    results = (
        survey.by(agent)
        .by(Model("test"))
        .run(
            n=2,
            disable_remote_inference=True,
            disable_remote_cache=True,
            cache=False,
            stop_on_exception=True,
        )
    )

    assert seen == [["Beta", "Alpha", "Other"]] * 2
    assert results.select("question_options.pick").to_list() == seen
    assert results.select("answer.pick").to_list() == ["Beta", "Beta"]
    assert question.question_options == ["Alpha", "Beta", "Other"]


def test_each_interviews_order_is_reproduced_by_its_recorded_seed():
    options = ["Alpha", "Beta", "Gamma", "Delta", "Other"]
    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name="pick",
                question_text="Pick one.",
                question_options=options,
            )
        ],
        questions_to_randomize=["pick"],
        options_to_pin={"pick": ["Other"]},
    )
    results = survey.by(Model("test", canned_response="Alpha")).run(
        n=8,
        disable_remote_inference=True,
        disable_remote_cache=True,
        cache=False,
        stop_on_exception=True,
    )

    draws = [result["randomization"] for result in results]
    for draw in draws:
        order = draw["option_orders"]["pick"]
        assert order[-1] == "Other"
        assert order == replay_option_draw(
            "pick",
            options,
            {"seed": draw["option_seeds"]["pick"], "pin_options": ["Other"]},
        )
    # Each interview draws its own seed.
    assert len({draw["option_seeds"]["pick"] for draw in draws}) == 8


def test_permutation_seeds_survive_reload_and_older_interviews_have_none():
    fields = dict(
        scenario_id="s", agent_id="a", model_id="m", total_tasks=0, task_ids=[]
    )
    definition = InterviewDefinition(
        interview_id="i",
        job_id="j",
        question_option_permutations={"pick": ["b", "a"]},
        question_option_permutation_seeds={"pick": 7},
        **fields,
    )

    restored = InterviewDefinition.from_dict("i", "j", definition.to_dict())
    assert restored.question_option_permutation_seeds == {"pick": 7}
    older = InterviewDefinition.from_dict("i", "j", fields)
    assert older.question_option_permutation_seeds == {}
