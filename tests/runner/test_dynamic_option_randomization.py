import json
import random

import pytest

from edsl import (
    Agent,
    Model,
    QuestionList,
    QuestionMultipleChoice,
    Scenario,
    ScenarioList,
    Survey,
)
from edsl.runner import Runner
from edsl.runner.models import InterviewDefinition
from edsl.runner.render import RenderService
from edsl.runner.service import JobService
from edsl.questions.probabilistic_response import ProbabilisticResponse


@pytest.mark.parametrize(
    "source",
    ["scenario", "prior_answer", "prior_with_other", "prior_with_existing_other"],
)
@pytest.mark.parametrize("randomize", [False, True])
@pytest.mark.parametrize("use_code", [False, True])
def test_dynamic_options_match_prompts_codes_and_results(
    monkeypatch, source, randomize, use_code
):
    monkeypatch.setattr(random, "getrandbits", lambda bits: 0)
    options = ["Alpha", "Beta", "Gamma", "Other"]
    questions = []
    if source == "scenario":
        option_spec = "{{ scenario.options }}"
    else:
        questions.append(
            QuestionList(question_name="pool", question_text="List the options.")
        )
        option_spec = "{{ pool.answer }}"
        if source in {"prior_with_other", "prior_with_existing_other"}:
            option_spec = {"from": "{{ pool.answer }}", "add": ["Other"]}
    question = QuestionMultipleChoice(
        question_name="pick",
        question_text="Pick one.",
        question_options=option_spec,
        use_code=use_code,
    )
    questions.append(question)
    survey = Survey(
        questions,
        questions_to_randomize=["pick"] if randomize else [],
        options_to_pin={"pick": ["Other"]},
    )
    prompts = []

    def response(user_prompt, system_prompt, files_list):
        if "List the options." in user_prompt:
            return json.dumps(options[:-1] if source == "prior_with_other" else options)
        prompts.append(user_prompt)
        return "0" if use_code else json.dumps("Beta" if randomize else "Alpha")

    job = survey.by(Model("test", func=response))
    if source == "scenario":
        job = job.by(ScenarioList.from_list("options", [options]))
    results = job.run(
        n=2,
        disable_remote_inference=True,
        disable_remote_cache=True,
        cache=False,
        stop_on_exception=True,
    )

    expected = ["Beta", "Gamma", "Alpha", "Other"] if randomize else options
    assert results.select("question_options.pick").to_list() == [expected] * 2
    assert results.select("answer.pick").to_list() == [expected[0]] * 2
    assert len(prompts) == 2
    for prompt in prompts:
        positions = [prompt.index(option) for option in expected]
        assert positions == sorted(positions)
    assert question.question_options == option_spec


@pytest.mark.parametrize("probabilistic", [False, True])
def test_dynamic_direct_answers_are_isolated_and_recorded(monkeypatch, probabilistic):
    monkeypatch.setattr(random, "getrandbits", lambda bits: 0)
    seen = []

    def answer_question_directly(self, question, scenario):
        seen.append((scenario["respondent"], list(question.question_options)))
        answer = question.question_options[0]
        question.question_options.reverse()
        return {"probabilities": [1, 0, 0, 0]} if probabilistic else answer

    agent = Agent()
    agent.add_direct_question_answering_method(answer_question_directly)
    question = QuestionMultipleChoice(
        question_name="pick",
        question_text="Pick one.",
        question_options="{{ scenario.options }}",
        probabilistic_response=(
            ProbabilisticResponse(resolution="mode") if probabilistic else None
        ),
    )
    scenarios = ScenarioList(
        [
            Scenario(
                {"respondent": "first", "options": ["Alpha", "Beta", "Gamma", "Other"]}
            ),
            Scenario(
                {"respondent": "second", "options": ["One", "Two", "Three", "Other"]}
            ),
        ]
    )
    results = (
        Survey(
            [question],
            questions_to_randomize=["pick"],
            options_to_pin={"pick": ["Other"]},
        )
        .by(scenarios)
        .by(agent)
        .by(Model("test"))
        .run(
            disable_remote_inference=True,
            disable_remote_cache=True,
            cache=False,
            stop_on_exception=True,
        )
    )

    recorded = dict(
        results.select("scenario.respondent", "question_options.pick").to_list()
    )
    assert (
        dict(seen)
        == recorded
        == {
            "first": ["Beta", "Gamma", "Alpha", "Other"],
            "second": ["Two", "Three", "One", "Other"],
        }
    )
    assert scenarios[0]["options"] == ["Alpha", "Beta", "Gamma", "Other"]
    assert question.question_options == "{{ scenario.options }}"
    assert dict(results.select("scenario.respondent", "answer.pick").to_list()) == {
        "first": "Beta",
        "second": "Two",
    }


def test_invalid_dynamic_options_fail_one_interview_without_stopping_batch():
    question = QuestionMultipleChoice(
        question_name="pick",
        question_text="Pick one.",
        question_options="{{ scenario.options }}",
    )
    survey = Survey([question], questions_to_randomize=["pick"])
    scenarios = ScenarioList(
        [
            Scenario({"respondent": "valid", "options": ["A", "B"]}),
            Scenario({"respondent": "invalid", "options": "not a list"}),
        ]
    )

    results = (
        survey.by(scenarios)
        .by(Model("test", func=lambda *args: "A"))
        .run(
            disable_remote_inference=True,
            disable_remote_cache=True,
            cache=False,
            stop_on_exception=False,
        )
    )

    rows = {row.scenario["respondent"]: row for row in results}
    assert rows["valid"].answer["pick"] == "A"
    assert rows["invalid"].answer.get("pick") is None
    assert results.has_unfixed_exceptions


def test_stored_draws_survive_reload_and_repeated_rendering(monkeypatch):
    seeds = iter([0, 1])
    monkeypatch.setattr(random, "getrandbits", lambda bits: next(seeds))
    question = QuestionMultipleChoice(
        question_name="pick",
        question_text="Pick one.",
        question_options="{{ scenario.options }}",
        use_code=True,
    )
    survey = Survey(
        [question],
        questions_to_randomize=["pick"],
        options_to_pin={"pick": ["Other"]},
    )
    runner = Runner()
    handle = runner.submit(
        survey.by(
            ScenarioList.from_list("options", [["Alpha", "Beta", "Gamma", "Other"]])
        ).by(Model("test", canned_response="0")),
        n=2,
        cache=False,
    )
    definitions = runner.service._jobs.get_definition(handle.job_id)
    renderer = RenderService(runner._storage)
    expected = [
        ["Beta", "Gamma", "Alpha", "Other"],
        ["Alpha", "Gamma", "Beta", "Other"],
    ]
    for index, interview_id in enumerate(definitions.interview_ids):
        original = runner.service._interviews.get_definition(
            handle.job_id, interview_id
        )
        stored = json.loads(json.dumps(original.to_dict()))
        restored = InterviewDefinition.from_dict(interview_id, handle.job_id, stored)
        assert restored.question_option_randomizations == {
            "pick": {"seed": index, "pin_options": ["Other"]}
        }
        runner.service._interviews.create(restored)
        first = renderer.render_task(handle.job_id, interview_id, restored.task_ids[0])
        random.random()  # Unrelated global RNG usage cannot change the stored draw.
        second = renderer.render_task(handle.job_id, interview_id, restored.task_ids[0])
        assert first.user_prompt == second.user_prompt
        assert first.cache_key == second.cache_key
        positions = [first.user_prompt.index(option) for option in expected[index]]
        assert positions == sorted(positions)

    # Batch rendering/execution must agree with the single-task rendering path.
    results = handle.results(stop_on_exception=True)
    assert results.select("question_options.pick").to_list() == expected
    assert results.select("answer.pick").to_list() == ["Beta", "Alpha"]
    for seed, (result, order) in enumerate(zip(results, expected)):
        randomization = result["randomization"]
        assert randomization["option_orders"]["pick"] == order
        assert randomization["option_seeds"]["pick"] == seed
        assert randomization["policies"]["pick"] == ["randomized_option_order"]


def test_old_interview_definitions_have_no_deferred_draw():
    definition = InterviewDefinition.from_dict(
        "interview",
        "job",
        {
            "scenario_id": "scenario",
            "agent_id": "agent",
            "model_id": "model",
            "total_tasks": 0,
            "task_ids": [],
        },
    )
    assert definition.question_option_randomizations == {}
    options = ["Alpha", "Beta"]
    assert (
        JobService._resolve_interview_options(
            {"question_name": "pick", "question_options": "{{ scenario.options }}"},
            definition,
            {},
            {"options": options},
        )
        == options
    )


def test_unresolved_options_are_not_shuffled_or_replaced_with_placeholders():
    definition = InterviewDefinition(
        interview_id="interview",
        job_id="job",
        scenario_id="scenario",
        agent_id="agent",
        model_id="model",
        total_tasks=0,
        task_ids=[],
        question_option_randomizations={"pick": {"seed": 0, "pin_options": []}},
    )
    question_data = {
        "question_name": "pick",
        "question_options": "{{ missing.answer }}",
    }
    with pytest.raises(ValueError, match="must resolve to a list"):
        JobService._resolve_interview_options(question_data, definition, {}, {})
    # A failed/skipped question must not prevent collection of other results.
    assert (
        JobService._resolve_interview_options(
            question_data,
            definition,
            {},
            {},
            strict=False,
        )
        == "{{ missing.answer }}"
    )


@pytest.mark.parametrize("dynamic", [True, False])
def test_sample_when_reached_records_only_displayed_choices(dynamic, tmp_path):
    options = [f"Movie {i:02}" for i in range(30)]
    source = "{{ pool.answer }}" if dynamic else options
    pick = QuestionMultipleChoice(
        question_name="pick",
        question_text="Choose a movie.",
        question_options=source,
        option_sample_size=3,
        use_code=True,
    )
    pool = QuestionList(question_name="pool", question_text="List the movies.")
    survey = Survey([pool, pick])
    path = tmp_path / "sample.ep"
    survey.git.save(path)
    survey = Survey.git.load(path)
    assert survey.questions[1].question_options == source
    assert survey.questions[1].option_sample_size == 3

    def reply(user_prompt, system_prompt, files_list):
        return json.dumps(options) if "List the movies." in user_prompt else "0"

    results = survey.by(Model("test", func=reply)).run(
        n=4,
        disable_remote_inference=True,
        disable_remote_cache=True,
        cache=False,
        stop_on_exception=True,
    )
    seen = set()
    result_path = tmp_path / "answers.ep"
    results.git.save(result_path)
    results = type(results).git.load(result_path)
    for row, recorded in zip(
        results, results.select("question_options.pick").to_list()
    ):
        draw = row["randomization"]
        shown = draw["option_orders"]["pick"]
        assert len(shown) == len(set(shown)) == 3
        assert set(shown) <= set(options)
        assert shown == random.Random(draw["option_seeds"]["pick"]).sample(options, 3)
        assert row.answer["pick"] == shown[0]
        assert recorded == shown
        prompt = str(row["prompt"]["pick_user_prompt"])
        assert sorted(shown, key=prompt.index) == shown
        assert all(option not in prompt for option in set(options) - set(shown))
        seen.add(tuple(shown))
    assert len(seen) > 1


def test_skipped_dynamic_option_sample_has_no_exposure():
    pool = QuestionList(question_name="pool", question_text="List the movies.")
    pick = QuestionMultipleChoice(
        question_name="pick",
        question_text="Pick.",
        question_options="{{ pool.answer }}",
        option_sample_size=3,
    )
    survey = Survey([pool, pick]).add_stop_rule(
        "pool", "{{ pool.answer }} == ['Only one']"
    )
    row = survey.by(Model("test", canned_response='["Only one"]')).run(
        disable_remote_inference=True,
        disable_remote_cache=True,
        cache=False,
        stop_on_exception=True,
    )[0]
    assert row["randomization"]["exposure_events"]["pick"]["presented"] is False
    assert "pick" not in row["randomization"]["option_orders"]


@pytest.mark.parametrize("size", [0, -1, True, "1", 3])
def test_invalid_option_sample_size(size):
    from edsl.questions.exceptions import QuestionValueError

    with pytest.raises(QuestionValueError, match="option_sample_size"):
        QuestionMultipleChoice(
            question_name="q",
            question_text="Pick.",
            question_options=["A", "B"],
            option_sample_size=size,
        )


def test_sample_replays_after_interview_reload_and_validates_displayed_codes():
    from edsl.runner.question_resolution import resolve_question_for_validation
    from edsl.questions.exceptions import QuestionAnswerValidationError

    question = QuestionMultipleChoice(
        question_name="pick",
        question_text="Pick.",
        question_options=list("ABCDE"),
        option_sample_size=2,
        use_code=True,
    )
    runner = Runner()
    handle = runner.submit(
        Survey([question]).by(Model("test", canned_response="0")), cache=False
    )
    job_id = handle.job_id
    [interview_id] = runner.service.jobs.get_definition(job_id).interview_ids
    original = runner.service.interviews.get_definition(job_id, interview_id)
    restored = InterviewDefinition.from_dict(
        interview_id, job_id, json.loads(json.dumps(original.to_dict()))
    )
    runner.service.interviews.create(restored)
    renderer = RenderService(runner._storage)
    [task_id] = restored.task_ids
    first = renderer.render_task(job_id, interview_id, task_id)
    retry = renderer.render_task(job_id, interview_id, task_id)
    assert (first.user_prompt, first.cache_key) == (retry.user_prompt, retry.cache_key)
    resolved = resolve_question_for_validation(
        runner.service, job_id, interview_id, question.to_dict()
    )
    rendered = QuestionMultipleChoice.from_dict(resolved)
    assert len(rendered.question_options) == 2
    with pytest.raises(QuestionAnswerValidationError):
        rendered._validate_answer({"answer": 4})
    assert (
        handle.results(stop_on_exception=True).select("answer.pick").first()
        == rendered.question_options[0]
    )


def test_sampling_rejects_pins_and_unsupported_hosted_execution():
    from edsl.jobs.exceptions import JobsRunError
    from edsl.surveys.exceptions import SurveyError

    question = QuestionMultipleChoice(
        question_name="pick",
        question_text="Pick.",
        question_options=["A", "B"],
        option_sample_size=1,
    )
    survey = Survey([question])
    with pytest.raises(JobsRunError, match="Option sampling"):
        survey.by(Model("test")).run(offload_execution=True)
    pinned = Survey(
        [question], questions_to_randomize=["pick"], options_to_pin={"pick": ["A"]}
    )
    with pytest.raises(SurveyError, match="pinned"):
        Runner().submit(pinned.by(Model("test")))


@pytest.mark.parametrize("pool", [["A"], ["A", "A", "B"]])
def test_invalid_resolved_sample_pool_fails_only_its_interview(pool):
    question = QuestionMultipleChoice(
        question_name="pick",
        question_text="Pick.",
        question_options="{{ scenario.choices }}",
        option_sample_size=2,
        use_code=True,
    )
    results = (
        Survey([question])
        .by(ScenarioList.from_list("choices", [pool, ["A", "B"]]))
        .by(Model("test", canned_response="0"))
        .run(
            disable_remote_inference=True,
            disable_remote_cache=True,
            cache=False,
            stop_on_exception=False,
        )
    )
    assert results.has_unfixed_exceptions
    for row in results:
        if row.scenario["choices"] == pool:
            assert row.answer["pick"] is None
            assert "pick" not in row["randomization"]["option_orders"]
        else:
            assert row.answer["pick"] in ("A", "B")


def test_unresolved_sample_pool_cannot_fall_back_to_its_fixed_additions():
    definition = InterviewDefinition(
        interview_id="interview",
        job_id="job",
        scenario_id="scenario",
        agent_id="agent",
        model_id="model",
        total_tasks=1,
        task_ids=["pick"],
        question_option_randomizations={
            "pick": {"sample_size": 1, "seed": 0, "pin_options": []}
        },
    )
    data = {
        "question_name": "pick",
        "question_options": {"from": "{{ scenario.pool }}", "add": ["Other"]},
    }
    with pytest.raises(ValueError, match="resolve to a list"):
        JobService._resolve_interview_options(data, definition, {}, {})
    assert (
        JobService._resolve_interview_options(data, definition, {}, {}, strict=False)
        is None
    )


def test_a_draw_with_no_sample_size_is_a_shuffle():
    from edsl.surveys.option_draw import replay_option_draw

    options = ["a", "b", "c", "d"]
    shuffle = {"seed": 7, "pin_options": ["d"]}
    expected = replay_option_draw("pick", options, shuffle)

    assert replay_option_draw("pick", options, {**shuffle, "sample_size": None}) == (
        expected
    )
    assert sorted(expected) == options and expected[-1] == "d"
    assert (
        replay_option_draw(
            "pick", "{{ x }}", {**shuffle, "sample_size": None}, strict=False
        )
        == "{{ x }}"
    )


@pytest.mark.parametrize("dynamic", [False, True])
def test_option_sample_saved_per_interview(tmp_path, dynamic):
    from click.testing import CliRunner
    from edsl.__main__ import app

    pool = ["red", "blue", "green", "gold"]
    source = "{{ scenario.colors }}" if dynamic else pool
    q = QuestionMultipleChoice(
        question_name="color",
        question_text="Pick one.",
        question_options=source,
        option_sample_size=2,
        use_code=True,
    )
    path = tmp_path / "survey.ep"
    Survey([q]).git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    assert survey.questions[0].question_options == source
    assert survey.questions[0].option_sample_size == 2
    job = survey.by(Model("test", canned_response="0"))
    if dynamic:
        job = job.by(Scenario({"colors": pool}))
    results = job.run(
        n=3,
        disable_remote_inference=True,
        disable_remote_cache=True,
        cache=False,
        stop_on_exception=True,
    )
    saved = tmp_path / "rehearsal.ep"
    results.git.save(saved, sync_coop=False)
    run = CliRunner().invoke(
        app, ["results", "exposure", str(saved), "--question", "color", "--options"]
    )
    assert run.exit_code == 0, run.output
    data = json.loads(run.output)
    assert data["status"] == "ok"
    assert len(data["data"]["rows"]) == 3
    for row, audit in zip(results, data["data"]["rows"]):
        check = audit["options"]["color"]
        menu = check["displayed"]
        assert len(menu) == len(set(menu)) == 2
        assert set(menu) <= set(pool)
        assert check["order_matches"] is True
        assert check["answer_position"] == 1
        assert check["answer"] == menu[0]
        prompt = str(row["prompt"]["color_user_prompt"])
        assert f"0: {menu[0]}" in prompt and f"1: {menu[1]}" in prompt
