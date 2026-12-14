"""Service boundaries must not discard shared-state execution semantics."""

import json
from uuid import uuid4

import pytest

from edsl import Agent, InterviewSchedule, Model, QuestionFreeText, Survey
from edsl.runner.serialization import deserialize_job, serialize_job
from edsl.runner.service import JobService
from edsl.runner.storage import InMemoryStorage
from edsl.sharedstate import (
    Command,
    Machine,
    SharedState,
    SharedStateMap,
    SQLiteStateBackend,
    StateType,
    field,
    assign,
    state_field,
)


def counter_scope():
    machine = Machine(
        name="Counter",
        constants={},
        fields={"count": state_field(StateType.integer(), 0)},
        commands={
            "increment": Command(
                inputs={}, effects=(assign("count", field("count") + 1),)
            )
        },
        view={"count": field("count")},
        complete_when=field("count") >= 2,
    )
    states = SharedStateMap(SharedState(counter=machine), state_id=str(uuid4()))
    return states.by("room").counter


def counter_job():
    counter = counter_scope()
    question = QuestionFreeText(
        question_name="answer", question_text="Count: {{ shared_state.counter.count }}"
    )
    job = (
        Survey([counter.read(), question, counter.increment()])
        .by(Agent(name="first"), Agent(name="second"))
        .by(Model("test"))
    )
    job.run_config.parameters.interview_schedule = "serial"
    return job


@pytest.mark.parametrize("step", ["write", "read"])
def test_block_order_respects_shared_state_prerequisites(step):
    from edsl.surveys.exceptions import SurveyError

    counter = counter_scope()
    a, b, c = [QuestionFreeText(question_name=q, question_text=q) for q in "abc"]
    # A write after a, or a read anchored to a, makes b and c wait for a.
    items = (
        [a, counter.increment(), b, c] if step == "write" else [counter.read(), a, b, c]
    )
    survey = Survey(items)
    blocks = {"A": ["a"], "B": ["b"], "C": ["c"]}
    with pytest.raises(SurveyError, match="depends on 'a'"):
        survey.randomize_block_order("blocks", blocks, allowed_orders=[list("ABC"), list("BCA")])
    with pytest.raises(SurveyError, match="depends on 'a'"):
        survey.randomize_question_order("pair", ["a", "b"])

    survey.randomize_block_order("blocks", blocks, allowed_orders=[list("ACB")])
    restored = Survey.from_dict(survey.to_dict())
    results = restored.by(Model("test", canned_response="ok")).run(
        cache=False,
        disable_remote_inference=True,
        disable_remote_cache=True,
    )
    assert results[0]["randomization"]["exposure_order"] == list("acb")
    assert results[0].answer == dict.fromkeys("abc", "ok")


def test_runner_wire_preserves_schedule_and_steps():
    job = counter_job()
    for payload in (serialize_job(job), {**job.to_dict(), "_type": "Job"}):
        restored = deserialize_job(json.loads(json.dumps(payload)))
        assert restored.run_config.parameters.interview_schedule == "serial"
        assert (
            restored.survey.to_dict()["state_steps"]
            == job.survey.to_dict()["state_steps"]
        )


def test_separate_services_read_writes_and_reconstruct_provenance(tmp_path):
    storage = InMemoryStorage()

    def factory(job_id, state_map):
        return SQLiteStateBackend(
            state_map, tmp_path / job_id / f"{state_map.state_id}.sqlite"
        )

    def service():
        return JobService(storage, state_backend_factory=factory, distributed=True)

    job = counter_job()
    job_id, _, _ = service().submit_job(job)
    renderer = service()
    definition = renderer.jobs.get_definition(job_id)
    assert renderer._get_interview_schedule(job_id) == "serial"
    for index, interview_id in enumerate(definition.interview_ids):
        interview = renderer.interviews.get_definition(job_id, interview_id)
        task_id = interview.task_ids[0]
        view, _ = renderer.state_for_direct_answer(job_id, interview_id, task_id)
        assert view["counter"]["count"] == index
        # A separately constructed worker commits the answer and state effect.
        service().on_task_completed(job_id, interview_id, task_id, "ok", validated=True)

    published = storage.read_persistent(f"job:{job_id}:shared_state_results")
    bindings = service().shared_state_results(job_id)["bindings"]
    assert published["bindings"] == bindings
    assert len(bindings) == 1
    assert bindings[0]["entry_snapshots"][0]["state"]["counter"]["count"] == 0
    assert bindings[0]["exit_snapshots"][0]["state"]["counter"]["count"] == 2
    assert [e["version"] for e in bindings[0]["events"] if e["kind"] == "write"] == [
        1,
        2,
    ]


@pytest.mark.parametrize(
    "within_round,error",
    [
        ("concurrent", "requires a transition lock"),
        ("serial", "requires a transition lock"),
    ],
)
def test_uncoordinated_conditions_fail_before_creating_tasks(within_round, error):
    storage = InMemoryStorage()
    job = counter_job()
    step = job.survey._state_reads["answer"][0]
    condition = (
        SharedStateMap(step.definition, state_id=step.state_id)
        .by("room")
        .counter.is_complete()
    )
    job.run_config.parameters.interview_schedule = InterviewSchedule.rounds(
        count=2, within_round=within_round, stop_when=condition
    )
    with pytest.raises(ValueError, match=error):
        JobService(storage, distributed=True).submit_job(job)
    assert storage.stats()["persistent_keys"] == 0


def test_distributed_state_cannot_fall_back_to_local_disk():
    storage = InMemoryStorage()
    with pytest.raises(ValueError, match="configured distributed state backend"):
        JobService(storage, distributed=True).submit_job(counter_job())
    assert storage.stats()["persistent_keys"] == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"count": 0},
        {"count": True},
        {"count": 1.5},
        {"within_round": "unordered"},
        {"state_visibility": "eventual"},
        {"round_order": "random"},
        {"reveal": "live"},
    ],
)
def test_invalid_serialized_round_policy_creates_no_tasks(changes):
    from edsl.jobs.exceptions import JobsValueError

    payload = InterviewSchedule.rounds(count=2).to_dict() | changes
    job = counter_job()
    job.run_config.parameters.interview_schedule = InterviewSchedule.from_dict(payload)
    storage = InMemoryStorage()
    with pytest.raises(JobsValueError):
        JobService(storage, distributed=True).submit_job(job)
    assert storage.stats()["persistent_keys"] == 0


def test_snapshot_rounds_require_durable_checkpoint_capability(tmp_path):
    job = counter_job()
    job.run_config.parameters.interview_schedule = InterviewSchedule.rounds(count=2)
    storage = InMemoryStorage()
    service = JobService(
        storage,
        distributed=True,
        state_backend_factory=lambda _, state_map: SQLiteStateBackend(
            state_map, tmp_path / "state.sqlite"
        ),
    )
    with pytest.raises(ValueError, match="durable checkpoints"):
        service.submit_job(job)
    assert storage.stats()["persistent_keys"] == 0


@pytest.mark.parametrize(
    "module,anchor,dependency",
    [
        ("uniform_price_auction", "bid_1", "bid_0"),
        ("balanced_assignment", "experience", "age_group"),
    ],
)
@pytest.mark.parametrize("roundtrip", [False, True])
def test_state_command_inputs_create_task_dependencies(
    module, anchor, dependency, roundtrip, tmp_path
):
    from importlib import import_module
    from edsl.runner.models import TaskStatus

    example = import_module(f"edsl.examples.shared_state.{module}")
    survey = example.build_survey()[0]
    if roundtrip:
        survey = Survey.from_dict(survey.to_dict())
    service = JobService(
        InMemoryStorage(),
        distributed=True,
        state_backend_factory=lambda jid, state: SQLiteStateBackend(
            state, tmp_path / f"{jid}.sqlite"
        ),
    )
    jid, _, _ = service.submit_job(survey.by(Model("test")))
    iid = service.jobs.get_definition(jid).interview_ids[0]
    definitions = [
        service.tasks.get_definition(jid, iid, tid)
        for tid in service.interviews.get_definition(jid, iid).task_ids
    ]
    tasks = {task.question_name: task for task in definitions}
    assert tasks[dependency].task_id in tasks[anchor].depends_on
    assert service.tasks.get_status(tasks[anchor].task_id) == TaskStatus.PENDING


def independent_assignments():
    from edsl import QuestionCompute
    from edsl.sharedstate import balanced_allocator, current

    items = []
    for name in ("left", "right"):
        states = SharedStateMap(SharedState(**{name: balanced_allocator(["a", "b"])}))
        handle = getattr(states.by("study"), name)
        items.extend([
            handle.allocate(respondent_id=current.agent.respondent_id),
            handle.read(),
            QuestionCompute(
                question_name=name,
                question_text="{{ shared_state." + name + ".alternative }}",
                result_type="text",
            ),
        ])
    return items


def test_shuffled_allocation_observations_follow_interview_order(tmp_path):
    storage = InMemoryStorage()

    def service():
        return JobService(
            storage, distributed=True,
            state_backend_factory=lambda job, state: SQLiteStateBackend(
                state, tmp_path / job / f"{state.state_id}.sqlite"
            ),
        )

    survey = Survey(independent_assignments())
    survey.randomize_block_order(
        "blocks", {"A": ["left"], "B": ["right"]}, allowed_orders=[["B", "A"]]
    )
    job = survey.by(Agent(traits={"respondent_id": "one"})).by(Model("test"))
    job_id, _, _ = service().submit_job(job)
    interview_id, = service().jobs.get_definition(job_id).interview_ids
    interview = service().interviews.get_definition(job_id, interview_id)
    assert interview.question_order == ["right", "left"]
    tasks = {
        service().tasks.get_definition(job_id, interview_id, task).question_name: task
        for task in interview.task_ids
    }

    def read(name):
        return service().state_for_direct_answer(job_id, interview_id, tasks[name])

    first = read("right")
    assert set(first[0]) == {"right"}
    both = read("left")
    assert set(both[0]) == {"right", "left"}
    assert len(both[1]) == 2
    assert read("right") == first
    assert read("left") == both


def test_shared_snapshot_consumer_keeps_phase_barriers():
    from edsl.surveys.exceptions import SurveyError

    items = independent_assignments()
    items.insert(3, QuestionFreeText(
        question_name="ask", question_text="{{ shared_state.left.alternative }}"
    ))
    survey = Survey(items)
    with pytest.raises(SurveyError, match="depends on"):
        survey.randomize_block_order("blocks", {"A": ["left", "ask"], "B": ["right"]})


def test_quota_reads_keep_their_order_and_protect_shared_consumers():
    from edsl import QuestionCompute, QuestionFreeText, Survey
    from edsl.sharedstate import SharedState, SharedStateMap, completion_quota
    from edsl.sharedstate.completion_quota import quota_answer_template
    from edsl.surveys.exceptions import SurveyError

    buyers = SharedStateMap(SharedState(buyers=completion_quota(5))).by("wave").buyers

    def check(name):
        return QuestionCompute(question_name=name, result_type="text",
                               question_text=quota_answer_template("buyers"))

    def make(prompt):
        return Survey([
            buyers.read(), check("early"),
            QuestionFreeText(question_name="ask", question_text=prompt),
            buyers.read(), check("late"),
        ])

    blocks = {"A": ["early"], "B": ["ask"]}
    make("What did you buy?").randomize_block_order("topics", blocks)
    with pytest.raises(SurveyError, match="depends on"):
        make("{{ shared_state.buyers.met }}").randomize_block_order("topics", blocks)
    with pytest.raises(SurveyError, match="depends on"):
        make("What did you buy?").randomize_block_order(
            "topics", {"A": ["early", "ask"], "B": ["late"]}
        )
