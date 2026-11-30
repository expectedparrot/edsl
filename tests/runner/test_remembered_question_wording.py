"""Follow-ups must quote the question and answer from the same interview."""

from edsl import Agent, Model, QuestionFreeText, Scenario, ScenarioList, Survey
from edsl.caching import Cache


def transit_survey():
    survey = Survey(
        [
            QuestionFreeText(
                question_name="experience", question_text="What happened at {{ site }}?"
            ),
            QuestionFreeText(
                question_name="rating",
                question_text="At {{ scenario.site }}, {{ agent.name }} reported {{ experience.answer }}. What rating?",
            ),
            QuestionFreeText(question_name="reason", question_text="Why that rating?"),
        ]
    )
    survey.add_targeted_memory("reason", "rating")
    return survey


def test_recall_with_dependency_outside_targeted_memory():
    def respond(user_prompt, system_prompt, files_list):
        if "Why that rating?" in user_prompt:
            return "Because of the delay."
        if "What rating?" in user_prompt:
            return "The sign read {{ site }}"
        return "missed the bus" if "West" in user_prompt else "missed the train"

    survey = transit_survey()
    results = (
        survey.by(Agent(name="Ari"))
        .by(ScenarioList.from_list("site", ["West", "East"]))
        .by(Model("test", func=respond))
        .run(
            disable_remote_inference=True,
            disable_remote_cache=True,
            cache=False,
            stop_on_exception=True,
        )
    )
    seen = dict(results.select("scenario.site", "prompt.reason_user_prompt").to_list())
    assert set(seen) == {"West", "East"}
    for site, experience in [("West", "missed the bus"), ("East", "missed the train")]:
        prompt = str(seen[site])
        assert f"Question: At {site}, Ari reported {experience}. What rating?" in prompt
        assert "Answer: The sign read {{ site }}" in prompt
        assert "Question: What happened" not in prompt


def test_same_inputs_keep_each_interviews_answer_in_batch():
    from edsl.runner.render import RenderWorker
    from edsl.runner.service import JobService
    from edsl.runner.storage import InMemoryStorage

    survey = Survey([
        QuestionFreeText(question_name="trip", question_text="What happened?"),
        QuestionFreeText(question_name="reason", question_text="Why?"),
    ])
    survey.add_targeted_memory("reason", "trip")
    job = survey.by(Agent(name="Ari")).by(Model("test")).assign([(0, 0, 0), (0, 0, 0)])
    storage = InMemoryStorage()
    service = JobService(storage, distributed=True)
    job_id, _, _ = service.submit_job(job)
    interviews = service.jobs.get_definition(job_id).interview_ids
    assert len(interviews) == 2
    answers = dict(zip(interviews, ["missed the train", "caught the bus"]))
    worker = RenderWorker(storage, job_service=service)
    for first in worker.render_ready_tasks(job_id):
        service.on_task_completed(job_id, first.interview_id, first.task_id,
                                  answers[first.interview_id], validated=True)
    followups = worker.render_ready_tasks(job_id)
    assert len(followups) == 2
    for followup in followups:
        assert "Answer: " + answers[followup.interview_id] in str(followup.user_prompt)


def test_recall_without_stored_presentation():
    survey = transit_survey()
    invigilator = Agent(name="Ari").create_invigilator(
        survey=survey,
        question=survey["reason"],
        scenario=Scenario({"site": "West"}),
        current_answers={"experience": "a missed bus", "rating": "I wrote {{ site }}"},
        model=Model("test"),
        memory_plan=survey.memory_plan,
        cache=Cache(),
    )
    prompt = invigilator.get_prompts()["user_prompt"].text
    assert "Question: At West, Ari reported a missed bus. What rating?" in prompt
    assert "Answer: I wrote {{ site }}" in prompt


def test_literal_answer_is_not_rendered_again():
    survey = Survey(
        [
            QuestionFreeText(
                question_name="sign", question_text="What did the sign say?"
            ),
            QuestionFreeText(question_name="meaning", question_text="Was it clear?"),
        ]
    )
    survey.add_targeted_memory("meaning", "sign")
    invigilator = Agent().create_invigilator(
        survey=survey,
        question=survey["meaning"],
        scenario=Scenario({"site": "West"}),
        current_answers={"sign": "Next stop: {{ site }}"},
        model=Model("test"),
        memory_plan=survey.memory_plan,
        cache=Cache(),
    )
    assert (
        "Answer: Next stop: {{ site }}" in invigilator.get_prompts()["user_prompt"].text
    )
