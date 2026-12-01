"""
JobService - The core orchestrator for job execution.

Handles:
- Job submission and decomposition into interviews/tasks
- Task completion flow and dependency propagation
- Interview and job finalization
"""

import logging
import hashlib
import uuid
import time
from datetime import datetime
from typing import Any, TYPE_CHECKING
import random
import threading
from contextlib import nullcontext

logger = logging.getLogger(__name__)

from .storage import StorageProtocol
from .stores import JobStore, InterviewStore, TaskStore, AnswerStore
from .survey_cache import SurveyCache
from .transition_lock import serialized_transition

try:
    from .storage_sqlalchemy import reset_db_stats, get_db_stats
except ImportError:
    # sqlalchemy not installed — provide no-op stubs

    def reset_db_stats():
        pass

    def get_db_stats():
        return {"calls": 0, "elapsed_ms": 0}


from .models import (
    JobDefinition,
    JobState,
    InterviewDefinition,
    InterviewStatus,
    InterviewState,
    TaskDefinition,
    TaskStatus,
    Answer,
    RetryPolicy,
    DEFAULT_RETRY_POLICIES,
    generate_id,
)

# EDSL imports - relative since this module lives inside edsl package
from ..language_models import LanguageModel
from ..surveys import Survey
from ..surveys.base import EndOfSurvey
from ..results import Result, Results
from ..agents import Agent
from ..scenarios import Scenario

if TYPE_CHECKING:
    # Avoid circular import - these would be EDSL types
    pass


class JobService:
    """
    Top-level orchestrator for job execution.

    Combines all stores and handles the complete lifecycle of jobs,
    from submission through completion.
    """

    def __init__(
        self,
        storage: StorageProtocol,
        *,
        state_backend_factory=None,
        distributed=False,
        transition_lock=None,
    ):
        self._storage = storage
        self._state_backend_factory = state_backend_factory
        self._distributed = distributed
        self._transition_lock = transition_lock
        if distributed and not all(
            callable(getattr(storage, name, None))
            for name in (
                "increment_volatile_once",
                "satisfy_dependency_once",
                "get_or_set_volatile",
            )
        ):
            raise ValueError(
                "distributed execution requires atomic completion accounting"
            )
        self._jobs = JobStore(storage, idempotent=distributed)
        self._interviews = InterviewStore(storage, idempotent=distributed)
        self._tasks = TaskStore(storage, idempotent=distributed)
        self._answers = AnswerStore(storage)
        self._survey_cache = SurveyCache()
        self._job_stop_on_exception: dict[str, bool] = {}  # job_id -> stop_on_exception
        self._original_models: dict[str, dict[str, Any]] = (
            {}
        )  # job_id -> {model_id -> model_obj}
        self._original_key_lookups: dict[str, Any] = (
            {}
        )  # job_id -> run_config.environment.key_lookup
        self._interview_schedules: dict[str, Any] = {}
        self._round_snapshot_versions: dict[tuple, int] = {}
        self._round_snapshot_lock = threading.Lock()
        self._local_state_bindings: dict[tuple[str, str], Any] = {}
        self._state_checkpoints: dict[tuple[str, str], int] = {}
        # The most recent explicit state read remains the interview's local
        # snapshot until another read refreshes the same target.
        self._interview_state_snapshots: dict[
            tuple[str, str], tuple[dict[str, Any], dict[str, tuple[str, int]]]
        ] = {}
        self._interview_state_snapshot_lock = threading.Lock()

    def _state_binding(self, job_id: str, step):
        """Return the local execution binding for a serialized state step."""
        key = (job_id, step.state_id)
        if key not in self._local_state_bindings:
            import tempfile
            from pathlib import Path
            from ..sharedstate.backend import SQLiteStateBackend
            from ..sharedstate.model import SharedStateMap

            state_map = SharedStateMap(step.definition, state_id=step.state_id)
            path = (
                Path(tempfile.gettempdir())
                / "edsl-shared-state"
                / f"{step.state_id}.sqlite3"
            )
            if self._state_backend_factory is not None:
                binding = self._state_backend_factory(job_id, state_map)
            elif self._distributed:
                raise ValueError(
                    "shared state requires a configured distributed state backend"
                )
            else:
                binding = SQLiteStateBackend(state_map, path)
            self._local_state_bindings[key] = binding
            record = self._storage.read_persistent(f"job:{job_id}:shared_state") or {}
            saved = record.get(step.state_id)
            self._state_checkpoints[key] = (
                saved["checkpoint"] if saved is not None else binding.checkpoint()
            )
        return self._local_state_bindings[key]

    def _get_interview_schedule(self, job_id):
        if job_id not in self._interview_schedules:
            from ..jobs.interview_schedule import InterviewSchedule

            definition = self._jobs.get_definition(job_id)
            schedule = definition.interview_schedule if definition else "concurrent"
            self._interview_schedules[job_id] = (
                InterviewSchedule.from_dict(schedule)
                if isinstance(schedule, dict)
                else schedule
            )
        return self._interview_schedules[job_id]

    def _prepare_shared_state(self, job_id, survey, schedule):
        steps = [
            step
            for mapping in (
                getattr(survey, "_state_reads", {}),
                getattr(survey, "_state_writes", {}),
                getattr(survey, "_state_before_writes", {}),
            )
            for values in mapping.values()
            for step in values
        ]
        steps += [
            condition
            for condition in (
                getattr(schedule, "stop_when", None),
                getattr(schedule, "finalize_when", None),
            )
            if condition is not None
        ]
        if not steps:
            return
        from .._data_contracts import definition_fingerprint
        from ..sharedstate.dsl_runtime import default_runtime

        definitions = {}
        for step in steps:
            fingerprint = definition_fingerprint(step.definition.to_dict())
            if (
                step.state_id in definitions
                and definitions[step.state_id] != fingerprint
            ):
                raise ValueError("conflicting definitions for shared state_id")
            definitions[step.state_id] = fingerprint
            for machine in step.definition.machines.values():
                default_runtime().validate_capabilities(machine)
        # Persist submission checkpoints before any task becomes visible to workers.
        record = {}
        for step in steps:
            binding = self._state_binding(job_id, step)
            if (
                self._distributed
                and getattr(schedule, "finalize_when", None) is not None
                and not callable(getattr(binding, "is_finalized", None))
            ):
                raise ValueError(
                    "distributed finalization requires durable close inspection"
                )
            if (
                self._distributed
                and getattr(schedule, "state_visibility", None) == "snapshot"
                and not callable(getattr(binding, "pin_checkpoint", None))
            ):
                raise ValueError(
                    "snapshot rounds require a backend with durable checkpoints"
                )
            record[step.state_id] = {
                "definition": step.definition.to_dict(),
                "checkpoint": self._state_checkpoints[(job_id, step.state_id)],
            }
        self._storage.write_persistent(f"job:{job_id}:shared_state", record)

    def _pin_round_state(self, job_id, iteration, agent_traits):
        """Pin every map before a renderer in this group/round can mutate state.

        Persisted task dependencies release each group after its preceding
        round ends. Stable map order prevents a fast renderer from writing a
        map before a slower renderer has established that map's boundary.
        """
        if not self._distributed:
            return {}
        schedule = self._get_interview_schedule(job_id)
        if (
            getattr(schedule, "kind", None) != "rounds"
            or schedule.state_visibility != "snapshot"
        ):
            return {}
        from ..sharedstate.model import SharedState, SharedStateMap

        group = agent_traits[schedule.group_by] if schedule.group_by else "__all__"
        record = self._storage.read_persistent(f"job:{job_id}:shared_state") or {}
        pinned = {}
        for state_id, saved in sorted(record.items()):
            state_map = SharedStateMap(
                SharedState.from_dict(saved["definition"]), state_id=state_id
            )
            binding = self._state_binding(job_id, state_map)
            pinned[state_id] = binding.pin_checkpoint(["round", group, iteration])
        return pinned

    def read_state_for_question(
        self, job_id, survey, task_def, interview_id: str, agent_traits: dict
    ) -> tuple[dict[str, Any], tuple[tuple[str, int], ...]]:
        """Execute explicit reads immediately before a question is rendered."""
        # Reads can also perform before-question writes and persist observations.
        # Coordinate them with completion and hosted job retirement, including
        # renderers that already cached a task definition before cleanup began.
        lock = self._transition_lock(job_id) if self._transition_lock else nullcontext()
        with lock:
            return self._read_state_for_question(
                job_id, survey, task_def, interview_id, agent_traits
            )

    def _read_state_for_question(
        self, job_id, survey, task_def, interview_id: str, agent_traits: dict
    ) -> tuple[dict[str, Any], tuple[tuple[str, int], ...]]:
        round_versions = self._pin_round_state(job_id, task_def.iteration, agent_traits)
        before_steps = getattr(survey, "_state_before_writes", {}).get(
            task_def.question_name, []
        )
        steps = getattr(survey, "_state_reads", {}).get(task_def.question_name, [])
        cache_key = (job_id, interview_id)
        with self._interview_state_snapshot_lock:
            cached_view, cached_versions = self._interview_state_snapshots.get(
                cache_key, ({}, {})
            )
            if self._distributed:
                # Reconstruct the preceding read phase, never a later phase
                # left behind by another renderer or a delayed retry.
                cached_view, cached_versions = {}, {}
                for question in survey.questions:
                    if question.question_name == task_def.question_name:
                        break
                    if not getattr(survey, "_state_reads", {}).get(
                        question.question_name
                    ):
                        continue
                    saved = self._storage.read_persistent(
                        f"job:{job_id}:interview:{interview_id}:"
                        f"state_observation:{question.question_name}"
                    )
                    if saved is not None:
                        cached_view, cached_versions = saved["view"], saved["versions"]
            cached_view = dict(cached_view)
            cached_versions = dict(cached_versions)
        if not steps and not before_steps:
            return dict(cached_view), tuple(
                sorted(tuple(v) for v in cached_versions.values())
            )
        from ..sharedstate.model import resolve_read, resolve_write
        from ..sharedstate.steps import StepContext

        answers = {
            answer.question_name: answer.answer
            for answer in self._answers.get_all_for_interview(job_id, interview_id)
        }
        context = StepContext(
            answers=answers,
            interview_id=interview_id,
            agent_traits=agent_traits,
            run_context={"round": task_def.iteration + 1},
        )
        for step in before_steps:
            self._state_binding(job_id, step).apply(resolve_write(step, context))
        rendered = dict(cached_view)
        versions = dict(cached_versions)
        for read_index, step in enumerate(steps):
            binding = self._state_binding(job_id, step)
            operation = resolve_read(step, context)
            if self._distributed:
                from dataclasses import replace
                from uuid import NAMESPACE_URL, uuid5
                from .._data_contracts import canonical_data

                # Identity belongs to the read anchor, not to a render attempt.
                # PostgreSQL atomically stores/replays the first observation.
                operation = replace(
                    operation,
                    read_id=str(
                        uuid5(
                            NAMESPACE_URL,
                            canonical_data(
                                [
                                    job_id,
                                    interview_id,
                                    task_def.question_name,
                                    read_index,
                                    step.step_id,
                                ]
                            ),
                        )
                    ),
                )
            at_sequence = None
            schedule = self._get_interview_schedule(job_id)
            if (
                getattr(schedule, "kind", None) == "rounds"
                and schedule.state_visibility == "snapshot"
            ):
                group = (
                    agent_traits[schedule.group_by] if schedule.group_by else "__all__"
                )
                snapshot_key = (
                    job_id,
                    step.state_id,
                    group,
                    task_def.iteration,
                    operation.scope.canonical,
                )
                if self._distributed:
                    at_sequence = round_versions[step.state_id]
                else:
                    with self._round_snapshot_lock:
                        at_sequence = self._round_snapshot_versions.setdefault(
                            snapshot_key, binding.checkpoint()
                        )
            observed = binding.read(operation, at_sequence=at_sequence)
            rendered[step.target] = observed.value
            versions[step.target] = (observed.read_id, observed.version)
        with self._interview_state_snapshot_lock:
            self._interview_state_snapshots[cache_key] = (
                dict(rendered),
                dict(versions),
            )
        if self._distributed and steps:
            self._storage.write_persistent(
                f"job:{job_id}:interview:{interview_id}:"
                f"state_observation:{task_def.question_name}",
                {"view": rendered, "versions": versions},
            )
        return dict(rendered), tuple(sorted(tuple(v) for v in versions.values()))

    def state_for_direct_answer(
        self, job_id: str, interview_id: str, task_id: str
    ) -> tuple[dict[str, Any], tuple[tuple[str, int], ...]]:
        """Perform the same just-in-time reads for a non-LLM question."""
        task_def = self._tasks.get_definition(job_id, interview_id, task_id)
        survey_data = self._jobs.get_survey(job_id)
        if task_def is None or not survey_data:
            return {}, ()
        survey = self._survey_cache.get(survey_data)
        interview_def = self._interviews.get_definition(job_id, interview_id)
        agent_data = self._jobs.get_agent(job_id, interview_def.agent_id)
        traits = dict((agent_data or {}).get("traits", {}))
        if agent_data and agent_data.get("name"):
            traits.setdefault("name", agent_data["name"])
        return self.read_state_for_question(
            job_id, survey, task_def, interview_id, traits
        )

    @property
    def jobs(self) -> JobStore:
        return self._jobs

    @property
    def interviews(self) -> InterviewStore:
        return self._interviews

    @property
    def tasks(self) -> TaskStore:
        return self._tasks

    @property
    def answers(self) -> AnswerStore:
        return self._answers

    def get_model_for_task(self, job_id: str, model_id: str) -> Any:
        """
        Get the actual model object for LLM execution.

        Prefers the original (unserialized) model object if available,
        since some attributes like `func` don't survive serialization.
        Falls back to deserializing from stored dict.
        """
        # Prefer original model object (preserves func, closures, etc.)
        job_models = self._original_models.get(job_id)
        if job_models and model_id in job_models:
            return job_models[model_id]

        model_data = self._jobs.get_model(job_id, model_id)
        if model_data is None:
            return None

        return LanguageModel.from_dict(model_data)

    def get_key_lookup_for_job(self, job_id: str) -> Any:
        """Get the original key lookup object for local job execution."""
        return self._original_key_lookups.get(job_id)

    def has_group_stop_condition(self, job_id: str) -> bool:
        schedule = self._get_interview_schedule(job_id)
        return getattr(schedule, "stop_when", None) is not None or (
            self._distributed and getattr(schedule, "finalize_when", None) is not None
        )

    def restore_direct_task_info(self, job_id):
        """Reconstruct direct tasks from persisted objects, never client closures.

        Callers must decide which self-answering question types are safe to
        execute again after interruption (for example, pure compute questions).
        """
        from ..questions import QuestionBase

        definition = self._jobs.get_definition(job_id)
        if definition is None:
            raise ValueError(f"Job {job_id} not found")
        entries = []
        for iid in definition.interview_ids:
            interview = self._interviews.get_definition(job_id, iid)
            for tid in interview.task_ids:
                task = self._tasks.get_definition(job_id, iid, tid)
                if task.execution_type == "llm":
                    continue
                entries.append(
                    dict(
                        job_id=job_id,
                        interview_id=iid,
                        task_id=tid,
                        execution_type=task.execution_type,
                        agent=Agent.from_dict(
                            self._jobs.get_agent(job_id, task.agent_id)
                        ),
                        scenario=Scenario.from_dict(
                            self._jobs.get_scenario(job_id, task.scenario_id)
                        ),
                        question=QuestionBase.from_dict(
                            self._jobs.get_question(job_id, task.question_id)
                        ),
                        item_randomization_seed=interview.question_item_randomization_seeds.get(
                            task.question_name
                        ),
                    )
                )
        return entries

    def recover_scheduler(self, job_id):
        """Repair an interrupted API scheduler while its exclusive owner is held.

        Queued/running tasks belong to workers and are never redispatched here.
        The caller must publish queue entries and QUEUED status atomically.
        """
        if not self._distributed or self._transition_lock is None:
            raise ValueError("job recovery requires coordinated distributed execution")
        definition = self._jobs.get_definition(job_id)
        if definition is None:
            raise ValueError(f"Job {job_id} not found")
        from ..sharedstate.exceptions import CommandRejected

        for iid in definition.interview_ids:
            interview = self._interviews.get_definition(job_id, iid)
            for tid in interview.task_ids:
                try:
                    self._recover_task(job_id, iid, tid)
                except CommandRejected as exc:
                    # Run outside _recover_task's transition lock.
                    self.on_task_failed(
                        job_id,
                        iid,
                        tid,
                        "CommandRejected",
                        str(exc),
                        force_permanent=True,
                    )

    @serialized_transition
    def resume_worker_task(self, job_id, interview_id, task_id):
        """Repair a redelivered worker task before making another provider call.

        Returns its terminal status when no model call is needed, otherwise None.
        This is completion recovery, not ownership of an in-flight model call.
        """
        if not self._distributed:
            return None
        if self._jobs.get_state(job_id) == JobState.CANCELLED:
            return TaskStatus.SKIPPED
        task = self._tasks.get_definition(job_id, interview_id, task_id)
        if task is None:
            raise ValueError(f"Task {task_id} not found")
        if self._repair_if_terminal(job_id, task):
            return self._terminal_status(job_id, task_id)
        if (
            self._storage.read_volatile(f"job:{job_id}:task:{task_id}:accepted_answer")
            is not None
        ):
            self._skip_task(job_id, interview_id, task_id)
            return self._terminal_status(job_id, task_id)
        return None

    @serialized_transition
    def _recover_task(self, job_id, interview_id, task_id):
        if self._jobs.get_state(job_id) == JobState.CANCELLED:
            return
        task = self._tasks.get_definition(job_id, interview_id, task_id)
        if self._repair_if_terminal(job_id, task):
            return
        if (
            self._storage.read_volatile(f"job:{job_id}:task:{task_id}:accepted_answer")
            is not None
        ):
            self._skip_task(
                job_id, interview_id, task_id
            )  # resumes accepted completion
            return
        state = self._tasks.get_state(task_id)
        if state.status in {TaskStatus.READY, TaskStatus.RENDERING} or (
            state.status == TaskStatus.PENDING and state.unmet_deps == 0
        ):
            self._tasks.set_status(task_id, TaskStatus.READY)
            self._tasks.add_to_ready(job_id, task_id)

    # =========================================================================
    # Job Submission
    # =========================================================================

    def submit_job(
        self,
        job: Any,  # EDSL Job object
        user_id: str = "anonymous",
        retry_policies: dict[str, RetryPolicy] | None = None,
        n: int = 1,  # Number of iterations to run each interview
        job_id: str | None = None,  # Pre-generated job ID (for GCS upload flow)
        stop_on_exception: bool = False,  # Compatibility parameter (not used yet)
        interview_schedule=None,
    ) -> str:
        """
        Submit an EDSL Job for execution.

        This decomposes the job into interviews and tasks, storing all
        necessary data and initializing the execution pipeline.

        Args:
            job: EDSL Job object to execute
            user_id: User ID for tracking
            retry_policies: Custom retry policies by error type
            n: Number of iterations to run each interview. When n > 1,
               each (scenario, agent, model) combination is executed n times
               with different cache keys.
            job_id: Optional pre-generated job ID (for GCS upload flow)
            stop_on_exception: Whether to stop on first exception (reserved for future use)

        Returns the job_id.
        """
        submit_start = time.time()
        job_id = job_id or getattr(job, "id", None) or generate_id()
        from ..jobs.interview_schedule import (
            validate_interview_schedule,
            validate_distributed_interview_schedule,
        )

        job.replace_missing_objects()
        if interview_schedule is None:
            interview_schedule = job.run_config.parameters.interview_schedule
        validate_interview_schedule(job, interview_schedule, n)
        if self._distributed:
            validate_distributed_interview_schedule(
                interview_schedule, survey=job.survey
            )
            if (
                getattr(interview_schedule, "stop_when", None) is not None
                or getattr(interview_schedule, "finalize_when", None) is not None
            ) and self._transition_lock is None:
                raise ValueError("distributed stop/finalize requires a transition lock")
        if getattr(interview_schedule, "kind", None) == "rounds":
            n = interview_schedule.count
        self._prepare_shared_state(job_id, job.survey, interview_schedule)
        self._job_stop_on_exception[job_id] = stop_on_exception
        self._interview_schedules[job_id] = interview_schedule
        n_iterations = max(1, n)  # Ensure at least 1 iteration

        # Reset DB stats tracking for this submit
        reset_db_stats()

        # Reset TaskStore batch stats for profiling
        TaskStore.reset_batch_stats()

        # Prepare the job - fills in default Agent(), Model(), Scenario() if missing
        t0 = time.time()
        job.replace_missing_objects()
        from ..language_models.output_token_policy import token_limit_warnings

        token_limit_warnings(job.models, emit=True)
        assignment_plan = job.assignment_plan
        treatment_policy = getattr(job, "treatment_assignment", None)
        if treatment_policy is not None:
            treatment_policy.validate_for_job(job, iterations=n_iterations)
        logger.info(
            f"[SUBMIT {job_id[:8]}] replace_missing_objects: {(time.time() - t0) * 1000:.1f}ms"
        )

        # Extract components from the EDSL Job
        t0 = time.time()
        survey = job.survey if hasattr(job, "survey") else job._survey
        option_sample_sizes = {
            q.question_name: q.option_sample_size
            for q in survey.questions
            if getattr(q, "option_sample_size", None) is not None
        }
        for name in option_sample_sizes:
            if survey.options_to_pin.get(name):
                from ..surveys.exceptions import SurveyError

                raise SurveyError(
                    f"{name!r}: option sampling cannot be combined with pinned choices."
                )
        if survey.question_sampling is not None:
            survey._validate_question_sampling(survey.question_sampling)
        if survey.question_order["blocks"]:
            survey._validate_question_order(survey.question_order)
        scenarios = list(job.scenarios)
        agents = list(job.agents)
        models = list(job.models)

        # Get the DAG from the survey
        dag = self._extract_dag(survey)

        # Get questions from survey
        questions = self._extract_questions(survey)

        # Assign IDs to all resources
        scenario_ids = [self._get_or_create_id(s) for s in scenarios]
        agent_ids = [self._get_or_create_id(a) for a in agents]
        model_ids = [self._get_or_create_id(m) for m in models]
        scenario_map = dict(zip(scenario_ids, scenarios))
        agent_map = dict(zip(agent_ids, agents))
        model_map = dict(zip(model_ids, models))
        question_map = {self._get_or_create_id(q): q for q in questions}

        # Build question_name -> question_id mapping
        question_name_to_id = {}
        for q_id, q in question_map.items():
            q_name = self._get_question_name(q)
            question_name_to_id[q_name] = q_id

        # Detect QuestionThinking questions that carry their own model.
        # Register those models in the model store and build a mapping
        # from question_name -> model_id so tasks use the question's model.
        question_model_overrides: dict[str, str] = {}  # q_name -> model_id
        extra_models: dict[str, Any] = (
            {}
        )  # model_id -> model obj (NOT in cross-product)
        extra_models_batch: dict[str, dict] = {}
        for q in questions:
            if hasattr(q, "_model"):
                q_name = self._get_question_name(q)
                qm = q._model
                # Check if this model object is already registered (by identity)
                existing_id = None
                for mid, mobj in model_map.items():
                    if mobj is qm:
                        existing_id = mid
                        break
                if existing_id is None:
                    for mid, mobj in extra_models.items():
                        if mobj is qm:
                            existing_id = mid
                            break
                if existing_id:
                    question_model_overrides[q_name] = existing_id
                else:
                    qm_id = self._get_or_create_id(qm)
                    question_model_overrides[q_name] = qm_id
                    extra_models[qm_id] = qm
                    extra_models_batch[qm_id] = self._to_dict(qm)

        logger.info(
            f"[SUBMIT {job_id[:8]}] extract_components: {(time.time() - t0) * 1000:.1f}ms "
            f"(scenarios={len(scenarios)}, agents={len(agents)}, models={len(models)}, questions={len(questions)})"
        )

        # Merge retry policies with defaults
        effective_policies = dict(DEFAULT_RETRY_POLICIES)
        if retry_policies:
            effective_policies.update(retry_policies)

        # Store shared resources (with FileStore blob offloading) - using batch writes
        t0 = time.time()
        scenarios_batch = {}
        for s_id, s in scenario_map.items():
            scenario_dict = self._to_dict(s)
            # Offload any FileStore blobs to blob storage
            scenario_dict = self._offload_scenario_filestores(
                job_id, s_id, scenario_dict
            )
            scenarios_batch[s_id] = scenario_dict
        self._jobs.write_scenarios_batch(job_id, scenarios_batch)
        logger.info(
            f"[SUBMIT {job_id[:8]}] write_scenarios_batch ({len(scenarios_batch)}): {(time.time() - t0) * 1000:.1f}ms"
        )

        t0 = time.time()
        agents_batch = {a_id: self._to_dict(a) for a_id, a in agent_map.items()}
        self._jobs.write_agents_batch(job_id, agents_batch)
        logger.info(
            f"[SUBMIT {job_id[:8]}] write_agents_batch ({len(agents_batch)}): {(time.time() - t0) * 1000:.1f}ms"
        )

        t0 = time.time()
        models_batch = {m_id: self._to_dict(m) for m_id, m in model_map.items()}
        # Include any extra models from QuestionThinking questions
        models_batch.update(extra_models_batch)
        self._jobs.write_models_batch(job_id, models_batch)
        # Keep original model objects for local execution (func/closures don't serialize)
        all_models = dict(model_map)
        all_models.update(extra_models)
        self._original_models[job_id] = all_models
        run_config = getattr(job, "run_config", None)
        environment = getattr(run_config, "environment", None)
        self._original_key_lookups[job_id] = getattr(environment, "key_lookup", None)
        logger.info(
            f"[SUBMIT {job_id[:8]}] write_models_batch ({len(models_batch)}): {(time.time() - t0) * 1000:.1f}ms"
        )

        t0 = time.time()
        questions_batch = {q_id: self._to_dict(q) for q_id, q in question_map.items()}
        self._jobs.write_questions_batch(job_id, questions_batch)
        logger.info(
            f"[SUBMIT {job_id[:8]}] write_questions_batch ({len(questions_batch)}): {(time.time() - t0) * 1000:.1f}ms"
        )

        # Store the survey for skip logic evaluation
        t0 = time.time()
        survey_dict = self._to_dict(survey)
        self._jobs.write_survey(job_id, survey_dict)
        logger.info(
            f"[SUBMIT {job_id[:8]}] write_survey: {(time.time() - t0) * 1000:.1f}ms"
        )

        # Get questions to randomize (if any)
        questions_to_randomize = getattr(survey, "questions_to_randomize", []) or []
        full_shuffles = [name for name in questions_to_randomize if name not in option_sample_sizes]
        scale_policy = getattr(survey, "scale_direction_randomization", None)
        scale_question_names = (scale_policy or {}).get("questions", [])
        scale_assignments = {}
        scale_assignment_ids = {}

        # Resolve source positions in plan order, including duplicate rows.
        t0 = time.time()
        interview_ids = []
        interview_definitions = []  # Collect for batch creation
        all_task_definitions = []  # Collect for job_data cache
        all_direct_task_info = []  # Collect all direct-answer task info
        total_tasks_created = 0
        question_sampling_by_unit: dict[
            tuple[int, int, int], tuple[int, list[str], list[str]]
        ] = {}
        order_seeds_by_unit: dict[tuple[int, int, int], int] = {}

        for agent_index, scenario_index, model_index in assignment_plan.iter_indices():
            scenario_id = scenario_ids[scenario_index]
            scenario_obj = scenarios[scenario_index]
            agent_id, agent_obj = agent_ids[agent_index], agents[agent_index]
            model_id = model_ids[model_index]

            # Create n_iterations interviews for this combination
            for iteration in range(n_iterations):
                treatment_realization = None
                if treatment_policy is not None:
                    treatment_realization = treatment_policy.realize(
                        agent_index, agent_obj, model_index, iteration
                    )
                    if scenario_index != treatment_realization.scenario_index:
                        continue

                interview_id = generate_id()
                interview_ids.append(interview_id)

                sampled_questions, unselected_questions, question_sampling_seed = (
                    self._realize_question_sample(
                        survey,
                        questions,
                        question_sampling_by_unit,
                        (agent_index, scenario_index, iteration),
                    )
                )
                unselected_set = set(unselected_questions)
                interview_questions = [
                    question
                    for question in questions
                    if self._get_question_name(question) not in unselected_set
                ]

                # Generate randomized question options for this interview
                question_option_permutations = self._generate_question_permutations(
                    interview_questions,
                    full_shuffles,
                    getattr(survey, "options_to_pin", None),
                )
                scale_directions = {}
                scale_direction_seeds = {}
                assignment_key = (agent_index, scenario_index, iteration)
                if scale_question_names:
                    if assignment_key not in scale_assignments:
                        scale_assignment_ids[assignment_key] = generate_id()
                        scale_assignments[assignment_key] = {
                            name: (
                                seed := random.getrandbits(64),
                                random.Random(seed).choice(("forward", "reverse")),
                            )
                            for name in scale_question_names
                        }
                    questions_by_name = {
                        self._get_question_name(question): question
                        for question in questions
                    }
                    for name, (seed, direction) in scale_assignments[
                        assignment_key
                    ].items():
                        options = list(questions_by_name[name].question_options)
                        scale_directions[name] = direction
                        scale_direction_seeds[name] = seed
                        question_option_permutations[name] = (
                            options
                            if direction == "forward"
                            else list(reversed(options))
                        )
                question_item_randomization_seeds = {
                    self._get_question_name(question): random.getrandbits(64)
                    for question in interview_questions
                    if self._to_dict(question).get("randomize_items")
                }
                # Whole-list templates cannot be permuted until their inputs exist.
                # Persist the draw now so rendering/retries/validation use one order.
                question_option_randomizations = {}
                for question in interview_questions:
                    name = self._get_question_name(question)
                    if name in option_sample_sizes:
                        question_option_randomizations[name] = {
                            "seed": random.getrandbits(64),
                            "pin_options": [],
                            "sample_size": option_sample_sizes[name],
                        }
                    elif name in full_shuffles and isinstance(
                        self._to_dict(question).get("question_options"), (str, dict)
                    ):
                        question_option_randomizations[name] = {
                            "seed": random.getrandbits(64),
                            "pin_options": list(survey.options_to_pin.get(name, [])),
                        }

                question_order, question_order_seeds = self._realize_question_order(
                    survey,
                    questions,
                    order_seeds_by_unit,
                    (agent_index, scenario_index, iteration),
                )
                interview_dag = {name: set(parents) for name, parents in dag.items()}
                if question_order:
                    for before, after in zip(question_order, question_order[1:]):
                        interview_dag.setdefault(after, set()).add(before)

                # Create tasks for this interview
                # Pass agent and scenario objects for direct answer detection
                (
                    task_ids,
                    direct_task_info,
                    task_defs,
                ) = self._create_tasks_for_interview(
                    job_id=job_id,
                    interview_id=interview_id,
                    scenario_id=scenario_id,
                    agent_id=agent_id,
                    model_id=model_id,
                    questions=interview_questions,
                    question_name_to_id=question_name_to_id,
                    dag=interview_dag,
                    iteration=iteration,
                    agent=agent_obj,
                    scenario=scenario_obj,
                    question_model_overrides=question_model_overrides,
                )
                total_tasks_created += len(task_ids)
                all_task_definitions.extend(task_defs)

                # Collect direct task info with context for registry building
                for info in direct_task_info:
                    all_direct_task_info.append(
                        {
                            **info,
                            "job_id": job_id,
                            "interview_id": interview_id,
                            "agent": agent_obj,
                            "scenario": scenario_obj,
                            "question": interview_questions[info["question_index"]],
                            "item_randomization_seed": question_item_randomization_seeds.get(
                                self._get_question_name(
                                    interview_questions[info["question_index"]]
                                )
                            ),
                        }
                    )

                # Collect interview definition for batch creation
                interview_def = InterviewDefinition(
                    interview_id=interview_id,
                    job_id=job_id,
                    scenario_id=scenario_id,
                    agent_id=agent_id,
                    model_id=model_id,
                    total_tasks=len(task_ids),
                    task_ids=task_ids,
                    iteration=iteration,
                    question_option_permutations=question_option_permutations,
                    question_item_randomization_seeds=question_item_randomization_seeds,
                    treatment_assignment=(
                        treatment_realization.to_dict()
                        if treatment_realization is not None
                        else None
                    ),
                    scale_directions=scale_directions,
                    scale_direction_seeds=scale_direction_seeds,
                    scale_direction_assignment_id=scale_assignment_ids.get(
                        assignment_key
                    ),
                    sampled_questions=sampled_questions,
                    unselected_questions=unselected_questions,
                    question_sampling_seed=question_sampling_seed,
                    question_sampling_assignment_id=(
                        str(uuid.uuid5(uuid.NAMESPACE_URL, f"edsl:{job_id}:{agent_index}:{scenario_index}:{iteration}"))
                        if survey.question_sampling is not None else None
                    ),
                    question_order=question_order,
                    question_order_seeds=question_order_seeds,
                    question_order_blocks={block["name"]: list(block["questions"]) for block in survey.question_order["blocks"]},
                    randomization_assignment_id=(
                        str(uuid.uuid5(uuid.NAMESPACE_URL, f"edsl:{job_id}:{agent_index}:{scenario_index}:{iteration}"))
                        if question_order else None
                    ),
                    indices={
                        "agent": agent_index,
                        "scenario": scenario_index,
                        "model": model_index,
                    },
                    question_option_randomizations=question_option_randomizations,
                )
                interview_definitions.append(interview_def)

        tasks_prep_time = (time.time() - t0) * 1000

        if interview_schedule == "serial":
            definitions_by_id = {
                definition.task_id: definition for definition in all_task_definitions
            }
            for previous, current in zip(
                interview_definitions, interview_definitions[1:]
            ):
                previous_terminals = [
                    task_id
                    for task_id in previous.task_ids
                    if not definitions_by_id[task_id].dependents
                ]
                current_roots = [
                    task_id
                    for task_id in current.task_ids
                    if not definitions_by_id[task_id].depends_on
                ]
                for root_id in current_roots:
                    for terminal_id in previous_terminals:
                        definitions_by_id[root_id].depends_on.append(terminal_id)
                        definitions_by_id[terminal_id].dependents.append(root_id)
        elif getattr(interview_schedule, "kind", None) == "grouped_round_robin":
            definitions_by_id = {
                definition.task_id: definition for definition in all_task_definitions
            }
            agent_traits = {
                agent_id: agent.traits for agent_id, agent in agent_map.items()
            }
            grouped_interviews = {}
            for definition in interview_definitions:
                traits = agent_traits[definition.agent_id]
                group = traits[interview_schedule.group_by]
                order = traits[interview_schedule.order_by]
                grouped_interviews.setdefault(group, []).append((definition, order))

            for members in grouped_interviews.values():
                ordered = [
                    definition
                    for definition, _ in sorted(
                        members,
                        key=lambda member: (member[0].iteration, member[1]),
                    )
                ]
                for previous, current in zip(ordered, ordered[1:]):
                    previous_terminals = [
                        task_id
                        for task_id in previous.task_ids
                        if not definitions_by_id[task_id].dependents
                    ]
                    current_roots = [
                        task_id
                        for task_id in current.task_ids
                        if not definitions_by_id[task_id].depends_on
                    ]
                    for root_id in current_roots:
                        for terminal_id in previous_terminals:
                            definitions_by_id[root_id].depends_on.append(terminal_id)
                            definitions_by_id[terminal_id].dependents.append(root_id)
        elif getattr(interview_schedule, "kind", None) == "rounds":
            definitions_by_id = {
                definition.task_id: definition for definition in all_task_definitions
            }
            original_roots = {
                definition.interview_id: [
                    task_id
                    for task_id in definition.task_ids
                    if not definitions_by_id[task_id].depends_on
                ]
                for definition in interview_definitions
            }
            original_terminals = {
                definition.interview_id: [
                    task_id
                    for task_id in definition.task_ids
                    if not definitions_by_id[task_id].dependents
                ]
                for definition in interview_definitions
            }
            grouped_rounds = {}
            for definition in interview_definitions:
                traits = agent_map[definition.agent_id].traits
                group = (
                    traits[interview_schedule.group_by]
                    if interview_schedule.group_by
                    else "__all__"
                )
                grouped_rounds.setdefault(group, {}).setdefault(
                    definition.iteration, []
                ).append(definition)

            for rounds in grouped_rounds.values():
                for round_number, members in rounds.items():
                    if interview_schedule.order_by:
                        members.sort(
                            key=lambda definition: agent_map[
                                definition.agent_id
                            ].traits[interview_schedule.order_by]
                        )
                    if interview_schedule.round_order == "rotate" and len(members) > 1:
                        offset = round_number % len(members)
                        members[:] = members[offset:] + members[:offset]
                    if interview_schedule.within_round == "serial":
                        for previous, current in zip(members, members[1:]):
                            for root_id in original_roots[current.interview_id]:
                                for terminal_id in original_terminals[
                                    previous.interview_id
                                ]:
                                    definitions_by_id[root_id].depends_on.append(
                                        terminal_id
                                    )
                                    definitions_by_id[terminal_id].dependents.append(
                                        root_id
                                    )
                for previous_round, current_round in zip(
                    sorted(rounds), sorted(rounds)[1:]
                ):
                    previous_terminals = [
                        task_id
                        for definition in rounds[previous_round]
                        for task_id in original_terminals[definition.interview_id]
                    ]
                    current_roots = [
                        task_id
                        for definition in rounds[current_round]
                        for task_id in original_roots[definition.interview_id]
                    ]
                    for root_id in current_roots:
                        for terminal_id in previous_terminals:
                            definitions_by_id[root_id].depends_on.append(terminal_id)
                            definitions_by_id[terminal_id].dependents.append(root_id)

        logger.info(
            f"[SUBMIT {job_id[:8]}] prepare_tasks_for_interviews: {tasks_prep_time:.1f}ms "
            f"(interviews={len(interview_definitions)}, tasks={total_tasks_created})"
        )

        # Batch create all tasks (in chunks of 1000 for efficiency)
        t0 = time.time()
        TASK_BATCH_SIZE = 1000
        for i in range(0, len(all_task_definitions), TASK_BATCH_SIZE):
            batch = all_task_definitions[i : i + TASK_BATCH_SIZE]
            self._tasks.create_batch(batch)
        tasks_create_time = (time.time() - t0) * 1000

        batch_stats = TaskStore.get_batch_stats()
        logger.info(
            f"[SUBMIT {job_id[:8]}] tasks.create_batch: {tasks_create_time:.1f}ms "
            f"(calls={batch_stats['calls']}, tasks={batch_stats['total_tasks']})"
        )

        # Batch create all interviews (much faster than individual creates)
        t0 = time.time()
        self._interviews.create_batch(interview_definitions)
        logger.info(
            f"[SUBMIT {job_id[:8]}] interviews.create_batch ({len(interview_definitions)}): {(time.time() - t0) * 1000:.1f}ms"
        )

        # Create job definition
        t0 = time.time()
        job_def = JobDefinition(
            job_id=job_id,
            user_id=user_id,
            created_at=datetime.utcnow(),
            total_interviews=len(interview_ids),
            interview_ids=interview_ids,
            retry_policies=effective_policies,
            dag=dag,
            scenario_ids=list(scenario_map.keys()),
            agent_ids=list(agent_map.keys()),
            model_ids=list(model_map.keys()),
            question_ids=list(question_map.keys()),
            n_iterations=n_iterations,
            preserve_interview_order=assignment_plan.mode != "cross"
            or interview_schedule == "serial",
            interview_schedule=(
                interview_schedule.to_dict()
                if hasattr(interview_schedule, "to_dict")
                else interview_schedule
            ),
        )
        self._jobs.create(job_def)
        logger.info(
            f"[SUBMIT {job_id[:8]}] jobs.create: {(time.time() - t0) * 1000:.1f}ms"
        )

        total_submit_time = (time.time() - submit_start) * 1000

        # Get DB stats
        db_stats = get_db_stats()
        logger.info(
            f"[SUBMIT {job_id[:8]}] TOTAL submit_job: {total_submit_time:.1f}ms "
            f"(interviews={len(interview_ids)}, tasks={total_tasks_created}, "
            f"DB_CALLS={db_stats['calls']}, db_time={db_stats['elapsed_ms']:.1f}ms)"
        )

        # Return job data for caching - pass to background thread to avoid re-reading from PostgreSQL
        job_data = {
            "survey": survey_dict,
            "scenarios": scenarios_batch,
            "agents": agents_batch,
            "models": models_batch,
            "questions": questions_batch,
            # Cache interview and task definitions to avoid PostgreSQL reads during render
            "interview_defs": {
                idef.interview_id: idef.to_dict() for idef in interview_definitions
            },
            "task_defs": {
                tdef.task_id: tdef.to_dict() for tdef in all_task_definitions
            },
        }

        return job_id, all_direct_task_info, job_data

    def _create_tasks_for_interview(
        self,
        job_id: str,
        interview_id: str,
        scenario_id: str,
        agent_id: str,
        model_id: str,
        questions: list,
        question_name_to_id: dict[str, str],
        dag: dict[str, set[str]],
        iteration: int = 0,
        agent: Any = None,
        scenario: Any = None,
        question_model_overrides: dict[str, str] | None = None,
    ) -> tuple[list[str], list[dict]]:
        """
        Create all tasks for an interview.

        Transforms the survey's question-level DAG into task-level dependencies.

        Args:
            iteration: Which iteration this interview represents (0-indexed).
                       Used for cache key differentiation when n > 1.
            agent: EDSL Agent object (for detecting direct answer capability)
            scenario: EDSL Scenario object (for detecting direct answer capability)

        Returns:
            Tuple of (task_ids, direct_task_info) where direct_task_info contains
            info about tasks with execution_type != "llm" for building client registry.
        """
        from .direct_answer import detect_execution_type

        # Step 1: Generate task IDs and build question_name -> task_id mapping
        question_name_to_task_id = {}
        task_ids = []
        direct_task_info = []  # Info for building client-side DirectAnswerRegistry

        for q in questions:
            task_id = generate_id()
            q_name = self._get_question_name(q)
            question_name_to_task_id[q_name] = task_id
            task_ids.append(task_id)

        # Step 2: Transform DAG from question names to task IDs
        # Forward index: task -> tasks it depends on
        # Reverse index: task -> tasks that depend on it
        task_depends_on: dict[str, list[str]] = {t: [] for t in task_ids}
        task_dependents: dict[str, list[str]] = {t: [] for t in task_ids}

        for q_name, dep_q_names in dag.items():
            if q_name in question_name_to_task_id:
                task_id = question_name_to_task_id[q_name]
                for dep_q_name in dep_q_names:
                    if dep_q_name in question_name_to_task_id:
                        dep_task_id = question_name_to_task_id[dep_q_name]
                        task_depends_on[task_id].append(dep_task_id)
                        task_dependents[dep_task_id].append(task_id)

        # Step 3: Create task definitions (collect for batch write)
        task_definitions = []
        for i, q in enumerate(questions):
            task_id = task_ids[i]
            q_name = self._get_question_name(q)
            q_id = question_name_to_id[q_name]

            # Detect execution type (llm, agent_direct, or functional)
            execution_type = detect_execution_type(agent, q)

            # Use the question's own model for QuestionThinking
            task_model_id = model_id
            if question_model_overrides and q_name in question_model_overrides:
                task_model_id = question_model_overrides[q_name]

            task_def = TaskDefinition(
                task_id=task_id,
                job_id=job_id,
                interview_id=interview_id,
                scenario_id=scenario_id,
                question_id=q_id,
                question_name=q_name,
                agent_id=agent_id,
                model_id=task_model_id,
                depends_on=task_depends_on[task_id],
                dependents=task_dependents[task_id],
                iteration=iteration,
                execution_type=execution_type,
            )
            task_definitions.append(task_def)

            # Track non-LLM tasks for client-side registry
            if execution_type != "llm":
                direct_task_info.append(
                    {
                        "task_id": task_id,
                        "execution_type": execution_type,
                        "question_index": i,
                    }
                )

        # Step 4: Return task definitions (caller batches all tasks together for efficiency)
        return task_ids, direct_task_info, task_definitions

    # =========================================================================
    # Skip Logic Evaluation
    # =========================================================================

    @serialized_transition(clear_completion=False)
    def should_skip_task(
        self,
        job_id: str,
        interview_id: str,
        task_id: str,
        debug: bool = False,
        # Optional cached data to avoid redundant fetches
        cached_survey: Any = None,
        cached_question_index_map: dict[str, int] | None = None,
        cached_answers: dict[str, Any] | None = None,
        cached_scenario_data: dict | None = None,
        cached_agent_data: dict | None = None,
        cached_task_def: Any = None,
    ) -> tuple[bool, str | None]:
        """
        Check if a task should be skipped based on survey rules and current answers.

        Returns (should_skip, reason) tuple.

        A task should be skipped if:
        1. Any of its memory dependencies (prior questions) have answer=None (failed)
        2. Survey skip rules indicate it should be skipped (EndOfSurvey, jump rules)

        For performance, callers can pass cached data to avoid redundant fetches:
        - cached_survey: Pre-reconstructed Survey object
        - cached_question_index_map: Dict mapping question_name -> index
        - cached_answers: Dict of current answers for this interview
        - cached_scenario_data: Scenario dict for this task
        - cached_agent_data: Agent dict for this task
        - cached_task_def: TaskDefinition for this task
        """
        # Track fallback operations (when cache not used)
        fallback_ops = {
            "task_def": 0,
            "survey": 0,
            "index_loop": 0,
            "answers": 0,
            "scenario": 0,
            "agent": 0,
        }

        # Use cached task_def or fetch
        if cached_task_def is not None:
            task_def = cached_task_def
        else:
            task_def = self._tasks.get_definition(job_id, interview_id, task_id)
            fallback_ops["task_def"] = 1
        if task_def is None:
            return False, None

        # Use cached survey or fetch and reconstruct
        if cached_survey is not None:
            survey = cached_survey
        else:
            fallback_ops["survey"] = 1
            survey_data = self._jobs.get_survey(job_id)
            if survey_data is None:
                if debug:
                    print(f"  [skip] No survey data for job {job_id}")
                return False, None

            survey = self._survey_cache.get(survey_data)

        # An accepted answer may have committed its effects before a crash.
        # Let its callback resume even if those effects triggered the stop.
        if (
            self._distributed
            and self._storage.read_volatile(
                f"job:{job_id}:task:{task_id}:accepted_answer"
            )
            is not None
        ):
            return False, None
        if self.has_group_stop_condition(job_id):
            context = self._condition_context(job_id, interview_id)
            if self._task_should_stop(job_id, task_def, context):
                return (
                    True,
                    "Shared state stopped or the task would write finalized state",
                )

        # Use cached index map or search
        if cached_question_index_map is not None:
            question_index = cached_question_index_map.get(task_def.question_name)
        else:
            fallback_ops["index_loop"] = len(survey.questions)  # O(Q) loop
            question_index = None
            for i, q in enumerate(survey.questions):
                if q.question_name == task_def.question_name:
                    question_index = i
                    break

        if question_index is None:
            if debug:
                print(f"  [skip] Question {task_def.question_name} not found in survey")
            return False, None

        # Check if survey has any user-defined skip rules (not just default "go to next" rules)
        has_skip_rules = False
        if hasattr(survey, "rule_collection") and survey.rule_collection is not None:
            # non_default_rules contains only user-defined rules, not the auto-generated defaults
            non_default = getattr(survey.rule_collection, "non_default_rules", None)
            has_skip_rules = non_default is not None and len(non_default) > 0

        if debug:
            non_default_count = (
                len(survey.rule_collection.non_default_rules)
                if hasattr(survey.rule_collection, "non_default_rules")
                else 0
            )
            print(
                f"  [skip] Q{question_index}: {task_def.question_name}, {len(survey.questions)} questions, {non_default_count} skip rules"
            )

        # OPTIMIZATION: If survey has no user-defined skip rules, skip evaluation entirely
        # Default rules just say "go to next question", so nothing to skip
        # This avoids expensive rule_collection.skip_question_before_running() calls (O(N) per task)
        if not has_skip_rules:
            return False, None

        # Use cached answers or gather
        if cached_answers is not None:
            current_answers = cached_answers
        else:
            current_answers = self._gather_current_answers(job_id, interview_id)
            fallback_ops["answers"] = 1
        if debug:
            print(f"  [skip] Current answers: {len(current_answers)} answers")

        # Check if any memory dependency has failed (answer=None)
        memory_plan = survey.memory_plan
        question_name = task_def.question_name

        # Get prior questions this question depends on
        prior_questions = memory_plan.get(question_name, [])

        for prior_q_name in prior_questions:
            # Check if prior question's answer is None (failed)
            prior_answer = current_answers.get(prior_q_name)
            if prior_answer is None:
                # Check if this prior question was actually answered
                answer = self._answers.get(job_id, interview_id, prior_q_name)
                if answer is not None and answer.answer is None:
                    # Dependency failed - skip this question
                    return True, f"Memory dependency '{prior_q_name}' failed"

        # Build combined answers dict for rule evaluation
        # Format expected by rule evaluation: {question_name.answer: value}
        combined_answers = {}

        for key, value in current_answers.items():
            if not key.endswith(".answer"):
                combined_answers[f"{key}.answer"] = value
            else:
                combined_answers[key] = value

        # Use cached scenario/agent or fetch
        if cached_scenario_data is not None:
            scenario_data = cached_scenario_data
        else:
            scenario_data = self._jobs.get_scenario(job_id, task_def.scenario_id)
            fallback_ops["scenario"] = 1
        if scenario_data:
            # Keys MUST be prefixed with "scenario." so jinja_ize_dictionary in
            # surveys/rules/rule.py recognizes {{ scenario.X }} references. Without
            # the prefix the value is dropped and the rule evaluates against an empty
            # context. Mirrors SkipHandler._current_info_env in
            # interviews/answering_function.py.
            combined_answers.update(
                {f"scenario.{k}": v for k, v in scenario_data.items()}
            )

        if cached_agent_data is not None:
            agent_data = cached_agent_data
        else:
            agent_data = self._jobs.get_agent(job_id, task_def.agent_id)
            fallback_ops["agent"] = 1
        if agent_data and "traits" in agent_data:
            # Prefix with "agent." for the same reason as scenario keys above.
            combined_answers.update(
                {f"agent.{k}": v for k, v in agent_data["traits"].items()}
            )

        # Debug: report any fallback operations
        if debug and any(v > 0 for v in fallback_ops.values()):
            print(f"  [skip] FALLBACK OPS: {fallback_ops}")

        if debug:
            print(f"  [skip] Combined answers: {len(combined_answers)} keys")

        # Simulate the survey's navigation from the start to see whether
        # `question_index` is reached at all. We need a full walk (not a single
        # 1-step lookahead) because before-rules and after-rules can chain: a
        # before-rule on question A can jump to D, skipping B and C in between.
        # Mirrors SurveyNavigator's traversal but only asks "do we visit Q?".
        #
        # PERFORMANCE NOTE — O(Q^2) per interview when skip rules exist.
        # Each task at index Q triggers a walk of up to Q steps. Across the Q
        # tasks of one interview, total work is ~Q^2 / 2 walk steps. For surveys
        # WITHOUT user-defined skip rules this code is gated out at render.py
        # (`_has_skip_rules`) and at service.py:649 (`if not has_skip_rules`),
        # so the cost is zero. With skip rules:
        #   - small/medium surveys (<100 Q): negligible (<10 ms per batch)
        #   - large surveys (1000+ Q with rules): seconds per batch
        # The walk is correct but un-cached. The intended optimization, when
        # this becomes a bottleneck, is to compute the set of skipped indices
        # ONCE per interview in render.py (before the task loop) and pass it
        # via a new `cached_skipped_indices: frozenset[int]` kwarg, reducing
        # the per-task check to O(1) and the per-batch cost to O(Q * I).
        rc = survey.rule_collection
        pos = 0
        guard = len(survey.questions) + 1  # cycle guard
        while guard > 0 and pos < question_index:
            guard -= 1

            # Does a before-rule at `pos` fire? If yes, follow the FIRST matching
            # before-rule's next_q (its "jump target"); the questions in
            # [pos, jump_target) are skipped.
            jumped = False
            for rule in rc.applicable_rules(pos, before_rule=True):
                try:
                    if rule.evaluate(combined_answers):
                        pos = rule.next_q
                        jumped = True
                        break
                except Exception:
                    continue

            if not jumped:
                # No before-rule fired -> use after-rule navigation from pos
                # (default rule sends pos -> pos+1).
                try:
                    nxt = rc.next_question(pos, combined_answers).next_q
                except Exception:
                    nxt = pos + 1
                pos = nxt

            if pos == EndOfSurvey:
                return True, "EndOfSurvey reached during navigation"
            if pos > question_index:
                return True, f"Skip rule: navigation jumped past {question_index}"

        # We arrived exactly at question_index. One last check: does Q itself
        # have a before-rule that fires?
        if pos == question_index and rc.skip_question_before_running(
            question_index, combined_answers
        ):
            return True, "Skip rule evaluated to true before running"

        if debug:
            print(f"  [skip] No skip condition met for {task_def.question_name}")
        return False, None

    def _gather_current_answers(self, job_id: str, interview_id: str) -> dict[str, Any]:
        """Gather already-completed answers for an interview."""
        current = {}

        # Get all answers for this interview
        answers = self._answers.get_all_for_interview(job_id, interview_id)

        for answer in answers:
            current[answer.question_name] = answer.answer
            # Also add with .answer suffix for rule evaluation
            current[f"{answer.question_name}.answer"] = answer.answer
            # Include comments if present
            if answer.comment:
                current[f"{answer.question_name}_comment"] = answer.comment

        return current

    # =========================================================================
    # Task Completion
    # =========================================================================

    def _response_diagnostics(
        self, job_id, interview_id, question_name, raw, cached, metadata=None
    ):
        from ..language_models.response_metadata import response_metadata

        current = {**response_metadata(raw), **(metadata or {})}
        previous = self._answers.get(job_id, interview_id, question_name)
        prior = (previous.response_metadata or {}) if previous else {}
        history = list(prior.get("attempt_history", []))
        if previous and prior.get("failure"):
            history.append(
                {
                    **{
                        key: value
                        for key, value in prior.items()
                        if key != "attempt_history"
                    },
                    "raw_model_response": previous.raw_model_response,
                    "user_prompt": previous.user_prompt,
                    "system_prompt": previous.system_prompt,
                    "generated_tokens": previous.generated_tokens,
                    "cache_key": previous.cache_key,
                }
            )
        if history:
            current["attempt_history"] = history
        current["attempt_count"] = prior.get("attempt_count", 0) + 1
        current["retry_count"] = current["attempt_count"] - 1
        calls = current.get("provider_calls_attempted")
        if calls is None:
            # A raw response can represent multiple calls (e.g. an interview
            # question). Older workers without an explicit count remain unknown.
            calls = 0 if cached else None
        prior_calls = prior.get("provider_calls_attempted", 0)
        current["provider_calls_attempted"] = (
            prior_calls + calls
            if prior_calls is not None and calls is not None
            else None
        )
        if "failure" in current:
            current["failure"] = {
                **current["failure"],
                "retry_count": current["retry_count"],
            }
        return current

    def _resume_pending_completion(self, job_id, current_task_id):
        """Finish an interrupted accepted answer before a different transition.

        The transition lock permits one pending completion per job. Its journal
        entry precedes answer acceptance and all state effects, so another worker
        cannot finalize the state while those effects still need recovery.
        """
        if self._jobs.get_state(job_id) == JobState.CANCELLED:
            return
        pending = self._storage.read_volatile(f"job:{job_id}:pending_completion")
        if not pending or pending["task_id"] == current_task_id:
            return
        iid, tid = pending["interview_id"], pending["task_id"]
        task = self._tasks.get_definition(job_id, iid, tid)
        if not self._repair_if_terminal(job_id, task):
            accepted = self._storage.read_volatile(
                f"job:{job_id}:task:{tid}:accepted_answer"
            )
            if accepted is not None:
                from ..sharedstate.exceptions import CommandRejected

                try:
                    self._skip_task(job_id, iid, tid)  # replays the accepted answer
                except CommandRejected as exc:
                    self._tasks.set_error(tid, "CommandRejected", str(exc))
                    if self._record_terminal(job_id, task, TaskStatus.FAILED):
                        self._repair_terminal_task(job_id, task, TaskStatus.FAILED)
        self._storage.delete_volatile(f"job:{job_id}:pending_completion")

    def _clear_finished_completion(self, job_id):
        pending = self._storage.read_volatile(f"job:{job_id}:pending_completion")
        if pending and self._terminal_status(job_id, pending["task_id"]) in {
            TaskStatus.COMPLETED,
            TaskStatus.SKIPPED,
            TaskStatus.FAILED,
            TaskStatus.BLOCKED,
        }:
            self._storage.delete_volatile(f"job:{job_id}:pending_completion")

    def _task_should_stop(self, job_id, task, context):
        if self._stop_condition_reached(job_id, context):
            return True
        condition = getattr(self._get_interview_schedule(job_id), "finalize_when", None)
        if not self._distributed or condition is None:
            return False
        from .._data_contracts import canonical_data
        from ..sharedstate.model import resolve
        from ..sharedstate.exceptions import SharedStateResolutionError

        survey = self._survey_cache.get(self._jobs.get_survey(job_id))
        # Read-only follow-ups can observe settlement; new writes cannot change it.
        steps = list(getattr(survey, "_state_writes", {}).get(task.question_name, []))
        steps += getattr(survey, "_state_before_writes", {}).get(task.question_name, [])
        steps = [
            step
            for step in steps
            if step.state_id == condition.state_id and step.target == condition.target
        ]
        if not steps:
            return False
        scope = resolve(condition.scope, context)
        if not self._state_binding(job_id, condition).is_finalized(
            scope, condition.target
        ):
            return False
        for step in steps:
            try:
                write_scope = resolve(step.scope, context)
            except SharedStateResolutionError:
                # A scope chosen by this answer is not known at render time.
                # Check it again with the proposed answer before accepting it.
                continue
            if canonical_data(write_scope) == canonical_data(scope):
                return True
        return False

    def _condition_context(self, job_id, interview_id, answer_values=None):
        from ..sharedstate.steps import StepContext

        interview = self._interviews.get_definition(job_id, interview_id)
        agent = self._jobs.get_agent(job_id, interview.agent_id) or {}
        traits = dict(agent.get("traits", {}))
        if agent.get("name"):
            traits.setdefault("name", agent["name"])
        return StepContext(
            answers={
                answer.question_name: answer.answer
                for answer in self._answers.get_all_for_interview(job_id, interview_id)
            }
            | (answer_values or {}),
            interview_id=interview_id,
            agent_traits=traits,
            run_context={"round": interview.iteration + 1},
        )

    def _stop_condition_reached(self, job_id, context):
        """Latch distributed stops before finalization can change the predicate."""
        from .._data_contracts import canonical_data
        from ..sharedstate.dsl_runtime import Runtime
        from ..sharedstate.model import resolve

        condition = getattr(self._get_interview_schedule(job_id), "stop_when", None)
        if condition is None:
            return False
        scope = resolve(condition.scope, context)
        key = f"job:{job_id}:shared_state_stop:" + canonical_data(
            [condition.state_id, condition.target, scope]
        )
        if self._distributed and self._storage.read_volatile(key) is not None:
            return True
        snapshot = self._state_binding(job_id, condition).snapshot(scope)
        machine = condition.definition.machines[condition.target]
        reached = Runtime().complete(machine, snapshot.state[condition.target])
        if reached and self._distributed:
            self._storage.get_or_set_volatile(key, {"stopped": True})
        return reached

    def _finalize_shared_state(self, job_id, context):
        from ..sharedstate.model import resolve

        condition = getattr(self._get_interview_schedule(job_id), "finalize_when", None)
        if condition is not None:
            outcome = self._state_binding(job_id, condition).finalize(
                condition,
                resolve(condition.scope, context),
                execution_id=context.interview_id,
            )
            if getattr(outcome, "status", None) == "rejected":
                from ..sharedstate.exceptions import CommandRejected

                raise CommandRejected(outcome.reason_code)

    def _execute_shared_state_steps(
        self, job_id, interview_id, question_name, answer_value, validated
    ) -> None:
        """Run writes anchored to a successfully committed question answer."""
        if validated is False:
            return
        survey_data = self._jobs.get_survey(job_id)
        if not survey_data:
            return
        survey = self._survey_cache.get(survey_data)
        steps = getattr(survey, "_state_writes", {}).get(question_name, [])
        schedule = self._get_interview_schedule(job_id)
        if not steps and not (
            getattr(schedule, "stop_when", None) is not None
            or getattr(schedule, "finalize_when", None) is not None
        ):
            return
        from ..sharedstate.model import resolve_write
        from ..sharedstate.steps import StepContext

        answers = {
            answer.question_name: answer.answer
            for answer in self._answers.get_all_for_interview(job_id, interview_id)
        }
        answers[question_name] = answer_value
        interview_def = self._interviews.get_definition(job_id, interview_id)
        agent_data = self._jobs.get_agent(job_id, interview_def.agent_id)
        agent_traits = dict((agent_data or {}).get("traits", {}))
        if agent_data and agent_data.get("name"):
            agent_traits.setdefault("name", agent_data["name"])
        context = StepContext(
            answers=answers,
            interview_id=interview_id,
            agent_traits=agent_traits,
            run_context={"round": interview_def.iteration + 1},
        )
        for step in steps:
            self._state_binding(job_id, step).apply(resolve_write(step, context))
        if self._distributed:
            self._stop_condition_reached(job_id, context)
        self._finalize_shared_state(job_id, context)

    def _repair_terminal_task(self, job_id, task_def, status):
        """Replay terminal bookkeeping after a callback was interrupted.

        Call under the job transition lock. A terminal status is written only
        after the answer's state effects, so repairing it must not rerun them.
        """
        iid, tid = task_def.interview_id, task_def.task_id
        self._tasks.set_status(tid, status)
        self._storage.remove_from_set(f"job:{job_id}:ready_tasks", tid)
        if status in (TaskStatus.COMPLETED, TaskStatus.SKIPPED):
            for dependent_id in task_def.dependents:
                self._tasks.mark_dependency_satisfied(job_id, dependent_id, tid)
        else:
            self._propagate_failure(job_id, iid, task_def.dependents)
        method = {
            TaskStatus.COMPLETED: self._interviews.mark_task_completed,
            TaskStatus.SKIPPED: self._interviews.mark_task_skipped,
            TaskStatus.FAILED: self._interviews.mark_task_failed,
            TaskStatus.BLOCKED: self._interviews.mark_task_blocked,
        }[status]
        method(job_id, iid, tid)
        self._finish_interview_accounting(job_id, iid)

    def _finish_interview_accounting(self, job_id, interview_id):
        state = self._interviews.get_state(interview_id)
        if state != InterviewState.RUNNING:
            self._jobs.mark_interview_completed(
                job_id, interview_id, state == InterviewState.COMPLETED_WITH_FAILURES
            )
            self._publish_shared_state_results(job_id)

    def _repair_if_terminal(self, job_id, task_def):
        if not self._distributed:
            return False
        status = self._terminal_status(job_id, task_def.task_id)
        if status not in {
            TaskStatus.COMPLETED,
            TaskStatus.SKIPPED,
            TaskStatus.FAILED,
            TaskStatus.BLOCKED,
        }:
            return False
        self._repair_terminal_task(job_id, task_def, status)
        return True

    def _terminal_status(self, job_id, task_id):
        decision = self._storage.read_volatile(f"job:{job_id}:task:{task_id}:terminal")
        return (
            TaskStatus(decision["status"])
            if decision
            else self._tasks.get_status(task_id)
        )

    def _record_terminal(self, job_id, task_def, status):
        if not self._distributed:
            return True
        decision = self._storage.get_or_set_volatile(
            f"job:{job_id}:task:{task_def.task_id}:terminal", {"status": status.value}
        )
        if decision["status"] != status.value:
            self._repair_terminal_task(job_id, task_def, TaskStatus(decision["status"]))
            return False
        return True

    @serialized_transition
    def on_task_completed(
        self,
        job_id: str,
        interview_id: str,
        task_id: str,
        answer_value: Any,
        comment: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        raw_model_response: dict | None = None,
        generated_tokens: str | None = None,
        cached: bool = False,
        system_prompt: str | None = None,
        user_prompt: str | None = None,
        input_price_per_million_tokens: float | None = None,
        output_price_per_million_tokens: float | None = None,
        thinking_tokens: int | None = None,
        cache_key: str | None = None,
        validated: bool | None = None,
        answer_source: str | None = None,
        reasoning_summary: str | None = None,
        distribution: list[float] | None = None,
        resolution_draw: Any = None,
        resolution_seed: int | None = None,
        resolution_method: str | None = None,
        response_metadata: dict | None = None,
        question_presentation: dict[str, Any] | None = None,
    ) -> None:
        """Called when a task finishes successfully with an answer."""
        import time as _time

        _t_total = _time.monotonic()

        # Get task definition for question_name and model_id
        _t = _time.monotonic()
        task_def = self._tasks.get_definition(job_id, interview_id, task_id)
        _dt_get_def = (_time.monotonic() - _t) * 1000
        if task_def is None:
            raise ValueError(f"Task {task_id} not found")

        # Store answer with all metadata
        if (
            response_metadata is None
            and task_def.execution_type != "llm"
            and raw_model_response is None
        ):
            response_metadata = {"provider_calls_attempted": 0}
        if self._repair_if_terminal(job_id, task_def):
            return
        if (
            self._distributed
            and self.has_group_stop_condition(job_id)
            and self._storage.read_volatile(
                f"job:{job_id}:task:{task_id}:accepted_answer"
            )
            is None
            and self._task_should_stop(
                job_id,
                task_def,
                self._condition_context(
                    job_id, interview_id, {task_def.question_name: answer_value}
                ),
            )
        ):
            self._skip_task(job_id, interview_id, task_id)
            return
        answer = Answer(
            job_id=job_id,
            interview_id=interview_id,
            question_name=task_def.question_name,
            answer=answer_value,
            created_at=datetime.utcnow(),
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            comment=comment,
            cached=cached,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            thinking_tokens=thinking_tokens,
            raw_model_response=raw_model_response,
            generated_tokens=generated_tokens,
            model_id=task_def.model_id,
            input_price_per_million_tokens=input_price_per_million_tokens,
            output_price_per_million_tokens=output_price_per_million_tokens,
            cache_key=cache_key,
            validated=validated,
            answer_source=answer_source,
            reasoning_summary=reasoning_summary,
            distribution=distribution,
            resolution_draw=resolution_draw,
            resolution_seed=resolution_seed,
            resolution_method=resolution_method,
            response_metadata=self._response_diagnostics(
                job_id,
                interview_id,
                task_def.question_name,
                raw_model_response,
                cached,
                response_metadata,
            ),
            question_presentation=question_presentation,
        )
        _t = _time.monotonic()
        if self._distributed:
            # Accept the complete answer envelope before any answer storage or
            # state effect. All retries replay that envelope, even if the first
            # worker crashed before acknowledging its claim.
            if self._transition_lock is not None:
                self._storage.write_volatile(
                    f"job:{job_id}:pending_completion",
                    {"interview_id": interview_id, "task_id": task_id},
                )
            accepted = self._storage.get_or_set_volatile(
                f"job:{job_id}:task:{task_id}:accepted_answer", answer.to_dict()
            )
            answer = Answer.from_dict(
                job_id, interview_id, task_def.question_name, accepted
            )
        self._answers.store(answer)
        _dt_store = (_time.monotonic() - _t) * 1000
        self._execute_shared_state_steps(
            job_id,
            interview_id,
            task_def.question_name,
            answer.answer,
            answer.validated,
        )

        # Update task status
        _t = _time.monotonic()
        if not self._record_terminal(job_id, task_def, TaskStatus.COMPLETED):
            return
        self._tasks.set_status(task_id, TaskStatus.COMPLETED)
        _dt_set_status = (_time.monotonic() - _t) * 1000

        # Record this completion exactly once. The answer is stored and the status
        # set above unconditionally (both idempotent), but everything below —
        # satisfying dependents, incrementing the interview's completed counter and
        # finalizing the interview — is not, so a redelivered or raced duplicate
        # execution must stop here. See TaskStore.claim_terminal.
        if not self._tasks.claim_terminal(task_id):
            return

        # Notify dependents
        _t = _time.monotonic()
        for dependent_id in task_def.dependents:
            self._tasks.mark_dependency_satisfied(job_id, dependent_id, task_id)
        _dt_deps = (_time.monotonic() - _t) * 1000

        # Update interview status
        _t = _time.monotonic()
        self._interviews.mark_task_completed(job_id, interview_id, task_id)
        _dt_mark = (_time.monotonic() - _t) * 1000

        # Check if interview is done -> update job
        _t = _time.monotonic()
        interview_state = self._interviews.get_state(interview_id)
        if interview_state != InterviewState.RUNNING:
            had_failures = interview_state == InterviewState.COMPLETED_WITH_FAILURES
            self._jobs.mark_interview_completed(job_id, interview_id, had_failures)
            self._publish_shared_state_results(job_id)
        _dt_finalize = (_time.monotonic() - _t) * 1000

        _dt_total = (_time.monotonic() - _t_total) * 1000
        logger.info(
            f"[OTC_TIMING] task={task_id[:8]} total={_dt_total:.1f}ms "
            f"get_def={_dt_get_def:.1f} store={_dt_store:.1f} "
            f"set_status={_dt_set_status:.1f} deps={_dt_deps:.1f} "
            f"mark_completed={_dt_mark:.1f} finalize={_dt_finalize:.1f}"
        )

    def on_tasks_completed_batch(
        self,
        job_id: str,
        tasks: list[dict],
    ) -> None:
        """Batch version of on_task_completed for processing many cache hits at once.

        Each dict in tasks must have:
            interview_id, task_id, answer_value, and optionally:
            comment, input_tokens, output_tokens, raw_model_response,
            generated_tokens, cached, system_prompt, user_prompt,
            input_price_per_million_tokens, output_price_per_million_tokens,
            cache_key, validated, reasoning_summary
        """
        if not tasks:
            return

        if self._distributed:
            # Each cached completion uses the same replay-safe accounting path.
            # Aggregated increments lose the identity needed for deduplication.
            for task_info in tasks:
                self.on_task_completed(job_id=job_id, **task_info)
            return

        import time as _t

        _batch_t0 = _t.time()

        # 1. Build task_id -> interview_id map for flat batch lookup
        task_interview_map: dict[str, str] = {}
        for task_info in tasks:
            task_interview_map[task_info["task_id"]] = task_info["interview_id"]

        # 2. Single batch read for ALL task definitions across all interviews
        all_task_defs = self._tasks.get_definitions_flat_batch(
            job_id, task_interview_map
        )
        all_task_defs = {tid: td for tid, td in all_task_defs.items() if td is not None}
        _t_defs = (_t.time() - _batch_t0) * 1000

        # 3. Build and batch-store all answers
        _t0 = _t.time()
        now = datetime.utcnow()
        answers = []
        for task_info in tasks:
            task_def = all_task_defs.get(task_info["task_id"])
            if task_def is None:
                continue
            answers.append(
                Answer(
                    job_id=job_id,
                    interview_id=task_info["interview_id"],
                    question_name=task_def.question_name,
                    answer=task_info["answer_value"],
                    created_at=now,
                    system_prompt=task_info.get("system_prompt"),
                    user_prompt=task_info.get("user_prompt"),
                    comment=task_info.get("comment"),
                    cached=task_info.get("cached", False),
                    input_tokens=task_info.get("input_tokens"),
                    output_tokens=task_info.get("output_tokens"),
                    raw_model_response=task_info.get("raw_model_response"),
                    generated_tokens=task_info.get("generated_tokens"),
                    model_id=task_def.model_id,
                    input_price_per_million_tokens=task_info.get(
                        "input_price_per_million_tokens"
                    ),
                    output_price_per_million_tokens=task_info.get(
                        "output_price_per_million_tokens"
                    ),
                    cache_key=task_info.get("cache_key"),
                    validated=task_info.get("validated"),
                    reasoning_summary=task_info.get("reasoning_summary"),
                    response_metadata=self._response_diagnostics(
                        job_id,
                        task_info["interview_id"],
                        task_def.question_name,
                        task_info.get("raw_model_response"),
                        task_info.get("cached", False),
                        task_info.get("response_metadata"),
                    ),
                    question_presentation=task_info.get("question_presentation"),
                )
            )
        self._answers.store_batch(answers)
        for task_info in tasks:
            task_def = all_task_defs.get(task_info["task_id"])
            if task_def is not None:
                self._execute_shared_state_steps(
                    job_id,
                    task_info["interview_id"],
                    task_def.question_name,
                    task_info["answer_value"],
                    task_info.get("validated", True),
                )
        _t_answers = (_t.time() - _t0) * 1000

        # 4. Batch set all task statuses to COMPLETED
        _t0 = _t.time()
        completed_task_ids = [
            t["task_id"] for t in tasks if t["task_id"] in all_task_defs
        ]
        self._tasks.set_statuses_batch(completed_task_ids, TaskStatus.COMPLETED)
        _t_status = (_t.time() - _t0) * 1000

        # 5. Process dependencies (for each task's dependents)
        _t0 = _t.time()
        for task_info in tasks:
            task_def = all_task_defs.get(task_info["task_id"])
            if task_def is None:
                continue
            for dependent_id in task_def.dependents:
                self._tasks.mark_dependency_satisfied(job_id, dependent_id)
        _t_deps = (_t.time() - _t0) * 1000

        # 6. Batch increment interview completed counters
        _t0 = _t.time()
        interview_counts: dict[str, int] = {}
        for task_info in tasks:
            if task_info["task_id"] in all_task_defs:
                iid = task_info["interview_id"]
                interview_counts[iid] = interview_counts.get(iid, 0) + 1
        self._interviews.increment_completed_batch(interview_counts)
        _t_incr = (_t.time() - _t0) * 1000

        # 7. Batch finalize interviews and mark completed on job
        _t0 = _t.time()
        interview_ids = list(interview_counts.keys())
        self._interviews.finalize_batch(job_id, interview_ids)

        # Batch read states, then batch-update the job for all completed interviews
        interview_states = self._interviews.get_states_batch(interview_ids)
        completed_iids = []
        had_failures_iids: set[str] = set()
        for iid, state in interview_states.items():
            if state != InterviewState.RUNNING:
                completed_iids.append(iid)
                if state == InterviewState.COMPLETED_WITH_FAILURES:
                    had_failures_iids.add(iid)

        if completed_iids:
            self._jobs.mark_interviews_completed_batch(
                job_id, completed_iids, had_failures_iids
            )
            self._publish_shared_state_results(job_id)
        _t_finalize = (_t.time() - _t0) * 1000

        _total = (_t.time() - _batch_t0) * 1000
        print(
            f"[on_tasks_completed_batch] {len(tasks)} tasks, "
            f"{len(interview_counts)} interviews, "
            f"{len(completed_iids)} finalized: "
            f"defs={_t_defs:.0f}ms, answers={_t_answers:.0f}ms, "
            f"status={_t_status:.0f}ms, deps={_t_deps:.0f}ms, "
            f"incr={_t_incr:.0f}ms, finalize={_t_finalize:.0f}ms, "
            f"total={_total:.0f}ms",
            flush=True,
        )

    @serialized_transition
    def on_task_skipped(
        self,
        job_id: str,
        interview_id: str,
        task_id: str,
        skip_reason: str | None = None,
    ) -> None:
        """Called when a task is skipped due to skip logic."""
        self._skip_task(job_id, interview_id, task_id)

    def _skip_task(self, job_id, interview_id, task_id):
        """Skip bookkeeping; the caller holds the transition lock."""
        task_def = self._tasks.get_definition(job_id, interview_id, task_id)
        if task_def is None:
            raise ValueError(f"Task {task_id} not found")

        # Update task status
        if self._repair_if_terminal(job_id, task_def):
            return
        if self._distributed:
            accepted = self._storage.read_volatile(
                f"job:{job_id}:task:{task_id}:accepted_answer"
            )
            if accepted is not None:
                answer = Answer.from_dict(
                    job_id, interview_id, task_def.question_name, accepted
                )
                self._answers.store(answer)
                self._execute_shared_state_steps(
                    job_id,
                    interview_id,
                    task_def.question_name,
                    answer.answer,
                    answer.validated,
                )
                if self._record_terminal(job_id, task_def, TaskStatus.COMPLETED):
                    self._repair_terminal_task(job_id, task_def, TaskStatus.COMPLETED)
                return
        if self._distributed and self.has_group_stop_condition(job_id):
            context = self._condition_context(job_id, interview_id)
            if self._stop_condition_reached(job_id, context):
                self._finalize_shared_state(job_id, context)
        if not self._record_terminal(job_id, task_def, TaskStatus.SKIPPED):
            return
        self._tasks.set_status(task_id, TaskStatus.SKIPPED)

        # Notify dependents (skipped tasks still satisfy dependencies)
        for dependent_id in task_def.dependents:
            self._tasks.mark_dependency_satisfied(job_id, dependent_id, task_id)

        # Update interview status
        self._interviews.mark_task_skipped(job_id, interview_id, task_id)

        # Check if interview is done
        interview_state = self._interviews.get_state(interview_id)
        if interview_state != InterviewState.RUNNING:
            had_failures = interview_state == InterviewState.COMPLETED_WITH_FAILURES
            self._jobs.mark_interview_completed(job_id, interview_id, had_failures)
            self._publish_shared_state_results(job_id)

    @serialized_transition
    def on_task_failed(
        self,
        job_id: str,
        interview_id: str,
        task_id: str,
        error_type: str,
        error_message: str,
        force_permanent: bool = False,
        comment: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        raw_model_response: dict | None = None,
        generated_tokens: str | None = None,
        cached: bool = False,
        system_prompt: str | None = None,
        user_prompt: str | None = None,
        input_price_per_million_tokens: float | None = None,
        output_price_per_million_tokens: float | None = None,
        thinking_tokens: int | None = None,
        cache_key: str | None = None,
        validated: bool | None = None,
        reasoning_summary: str | None = None,
        response_metadata: dict | None = None,
    ) -> None:
        """Called when a task fails. Retries if policy allows, otherwise marks as permanent failure."""
        task_def = self._tasks.get_definition(job_id, interview_id, task_id)
        if task_def is None:
            raise ValueError(f"Task {task_id} not found")

        if self._repair_if_terminal(job_id, task_def):
            return

        if (
            self._distributed
            and self.has_group_stop_condition(job_id)
            and self._storage.read_volatile(
                f"job:{job_id}:task:{task_id}:accepted_answer"
            )
            is None
            and self._task_should_stop(
                job_id, task_def, self._condition_context(job_id, interview_id)
            )
        ):
            self._skip_task(job_id, interview_id, task_id)
            return

        metadata = dict(response_metadata or {})
        metadata.setdefault(
            "failure",
            {
                "stage": "render" if error_type == "render_error" else "execution",
                "code": error_type.upper(),
                "message": error_message,
            },
        )
        self._answers.store(
            Answer(
                job_id=job_id,
                interview_id=interview_id,
                question_name=task_def.question_name,
                answer=None,
                created_at=datetime.utcnow(),
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                comment=comment or error_message,
                cached=cached,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                thinking_tokens=thinking_tokens,
                raw_model_response=raw_model_response,
                generated_tokens=generated_tokens,
                model_id=task_def.model_id,
                input_price_per_million_tokens=input_price_per_million_tokens,
                output_price_per_million_tokens=output_price_per_million_tokens,
                cache_key=cache_key,
                validated=False,
                reasoning_summary=reasoning_summary,
                response_metadata=self._response_diagnostics(
                    job_id,
                    interview_id,
                    task_def.question_name,
                    raw_model_response,
                    cached,
                    metadata,
                ),
            )
        )

        # Check retry policy before marking as permanently failed
        # Skip retries if stop_on_exception is set for this job
        # Skip retries if caller has already exhausted retries (force_permanent)
        if not force_permanent and not self._job_stop_on_exception.get(job_id, False):
            job_def = self._jobs.get_definition(job_id)
            if job_def is not None:
                # Look up retry policy for this error type, fall back to a default retryable policy
                default_policy = RetryPolicy(
                    max_attempts=3, base_delay_seconds=0.5, retryable=True
                )
                policy = job_def.retry_policies.get(error_type, default_policy)

                if policy.retryable:
                    attempt_count = self._tasks.increment_attempt(task_id, error_type)
                    if attempt_count < policy.max_attempts:
                        # Reset task to READY and add back to the ready set for re-rendering
                        self._tasks.set_status(task_id, TaskStatus.READY)
                        self._tasks.add_to_ready(job_id, task_id)
                        return

        # Permanently failed — update task status and error
        self._tasks.set_error(task_id, error_type, error_message)
        if not self._record_terminal(job_id, task_def, TaskStatus.FAILED):
            return
        self._tasks.set_status(task_id, TaskStatus.FAILED)
        if self._distributed:
            self._storage.remove_from_set(f"job:{job_id}:ready_tasks", task_id)

        # Record this terminal outcome exactly once. Shares the counter with
        # on_task_completed, so a task is tallied once as completed XOR failed even
        # under duplicate delivery. See TaskStore.claim_terminal.
        if not self._tasks.claim_terminal(task_id):
            return

        # Propagate failure to dependents
        self._propagate_failure(job_id, interview_id, task_def.dependents)

        # Update interview status
        self._interviews.mark_task_failed(job_id, interview_id, task_id)

        # Check if interview is done
        interview_state = self._interviews.get_state(interview_id)
        if interview_state != InterviewState.RUNNING:
            had_failures = True  # We just had a failure
            self._jobs.mark_interview_completed(job_id, interview_id, had_failures)
            self._publish_shared_state_results(job_id)

    def _propagate_failure(
        self, job_id: str, interview_id: str, dependent_ids: list[str]
    ) -> None:
        """Mark every downstream task blocked exactly once.

        A dependency DAG can converge, so recursive path traversal revisits the
        same task many times (exponentially in a dense graph), over-counts
        blocked tasks, and repeatedly finalizes the interview.  Traverse by
        unique task ID and batch state changes instead.
        """
        if self._distributed:
            self._propagate_distributed_failure(job_id, dependent_ids)
            return
        blocked_ids: set[str] = set()
        frontier = list(dependent_ids)

        while frontier:
            current = list(dict.fromkeys(frontier))
            frontier = []
            unseen = [task_id for task_id in current if task_id not in blocked_ids]
            if not unseen:
                continue

            blocked_ids.update(unseen)
            definitions = self._tasks.get_definitions_batch(
                job_id, interview_id, unseen
            )
            for task_id in unseen:
                task_def = definitions.get(task_id)
                if task_def:
                    frontier.extend(task_def.dependents)

        ordered_ids = list(blocked_ids)
        statuses = self._tasks.get_statuses_batch(ordered_ids)
        terminal_statuses = {
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
            TaskStatus.SKIPPED,
            TaskStatus.BLOCKED,
        }
        newly_blocked_ids = [
            task_id
            for task_id in ordered_ids
            if statuses.get(task_id) not in terminal_statuses
        ]
        self._tasks.set_statuses_batch(newly_blocked_ids, TaskStatus.BLOCKED)
        self._tasks.set_errors_batch(
            newly_blocked_ids, "upstream_failure", "Blocked by failed dependency"
        )
        self._interviews.mark_tasks_blocked(
            job_id, interview_id, len(newly_blocked_ids), task_ids=newly_blocked_ids
        )

    def _propagate_distributed_failure(self, job_id, dependent_ids):
        """Follow cross-interview edges and reconcile previously blocked tasks."""
        seen = set()
        frontier = list(dependent_ids)
        while frontier:
            current = sorted(set(frontier) - seen)
            frontier = []
            if not current:
                continue
            seen.update(current)
            locations = self._tasks.get_locations_batch(current)
            if any(
                tid not in locations or locations[tid][0] != job_id for tid in current
            ):
                raise ValueError("missing or mismatched location for failed dependency")
            definitions = self._tasks.get_definitions_flat_batch(
                job_id, {tid: locations[tid][1] for tid in current}
            )
            for tid in current:
                definition = definitions.get(tid)
                if definition is None:
                    raise ValueError(f"Missing dependent task {tid}")
                status = self._terminal_status(job_id, tid)
                if status in (TaskStatus.COMPLETED, TaskStatus.SKIPPED):
                    continue
                frontier.extend(definition.dependents)
                if status == TaskStatus.FAILED:
                    self._tasks.set_status(tid, TaskStatus.FAILED)
                    self._storage.remove_from_set(f"job:{job_id}:ready_tasks", tid)
                    self._interviews.mark_task_failed(
                        job_id, definition.interview_id, tid
                    )
                else:
                    # Revisit BLOCKED nodes too: the prior process may have died
                    # between status, counters, and job finalization.
                    self._tasks.set_error(
                        tid, "upstream_failure", "Blocked by failed dependency"
                    )
                    if not self._record_terminal(
                        job_id, definition, TaskStatus.BLOCKED
                    ):
                        continue
                    self._tasks.set_status(tid, TaskStatus.BLOCKED)
                    self._storage.remove_from_set(f"job:{job_id}:ready_tasks", tid)
                    self._interviews.mark_task_blocked(
                        job_id, definition.interview_id, tid
                    )
                self._finish_interview_accounting(job_id, definition.interview_id)

    # =========================================================================
    # Job Status & Results
    # =========================================================================

    def get_progress(self, job_id: str) -> dict:
        """Get detailed progress for a job."""
        job_def = self._jobs.get_definition(job_id)
        if job_def is None:
            raise ValueError(f"Job {job_id} not found")

        job_status = self._jobs.get_status(job_id)
        job_state = self._jobs.get_state(job_id)

        # Aggregate task counts across all interviews
        total_tasks = 0
        completed_tasks = 0
        skipped_tasks = 0
        failed_tasks = 0
        blocked_tasks = 0
        pending_tasks = 0
        ready_tasks = 0
        running_tasks = 0

        for interview_id in job_def.interview_ids:
            interview_def = self._interviews.get_definition(job_id, interview_id)
            interview_status = self._interviews.get_status(interview_id)

            if interview_def:
                total_tasks += interview_def.total_tasks

            completed_tasks += interview_status.completed
            skipped_tasks += interview_status.skipped
            failed_tasks += interview_status.failed
            blocked_tasks += interview_status.blocked

        # Calculate pending/ready/running from remaining
        accounted = completed_tasks + skipped_tasks + failed_tasks + blocked_tasks
        remaining = total_tasks - accounted

        # Get ready task count from all jobs
        ready_tasks = self._tasks.get_ready_count(job_id)

        # Collect all task IDs for batch status check
        all_task_ids = []
        for interview_id in job_def.interview_ids:
            interview_def = self._interviews.get_definition(job_id, interview_id)
            if interview_def:
                all_task_ids.extend(interview_def.task_ids)

        # Batch fetch all task statuses in a single operation (O(1) Redis calls)
        if all_task_ids:
            task_statuses = self._tasks.get_statuses_batch(all_task_ids)
            # Count running tasks (RUNNING, RENDERING, or QUEUED)
            for task_id, status in task_statuses.items():
                if status in (
                    TaskStatus.RUNNING,
                    TaskStatus.RENDERING,
                    TaskStatus.QUEUED,
                ):
                    running_tasks += 1

        pending_tasks = max(0, remaining - ready_tasks - running_tasks)

        return {
            "job_id": job_id,
            "state": job_state.value,
            "total_interviews": job_def.total_interviews,
            "completed_interviews": job_status.completed_interviews,
            "failed_interviews": job_status.failed_interviews,
            "running_interviews": job_def.total_interviews - job_status.finished_count,
            "total_tasks": total_tasks,
            "completed_tasks": completed_tasks,
            "skipped_tasks": skipped_tasks,
            "failed_tasks": failed_tasks,
            "blocked_tasks": blocked_tasks,
            "pending_tasks": pending_tasks,
            "ready_tasks": ready_tasks,
            "running_tasks": running_tasks,
        }

    def get_progress_lightweight(self, job_id: str) -> dict:
        """Get progress using only counters (no task-status scan).

        Much faster than get_progress() because it only reads:
        - 1 job definition (cached after first read)
        - 1 job status (2 Redis reads: completed + failed interviews)
        - 1 job state (1 Redis read)
        - N interview statuses (4 reads each: completed, skipped, failed, blocked)

        Does NOT read individual task statuses (which requires 800+ reads).
        Running/pending/ready task counts are estimated from interview counters.
        """
        job_def = self._jobs.get_definition(job_id)
        if job_def is None:
            return {}

        job_status = self._jobs.get_status(job_id)
        job_state = self._jobs.get_state(job_id)

        # Batch read all interview definitions and statuses (2 pipeline calls
        # instead of N individual reads per interview)
        interview_ids = job_def.interview_ids
        interview_defs = self._interviews.get_definitions_batch(job_id, interview_ids)
        interview_statuses = self._interviews.get_statuses_batch(interview_ids)

        total_tasks = 0
        completed_tasks = 0
        skipped_tasks = 0
        failed_tasks = 0

        for interview_id in interview_ids:
            interview_def = interview_defs.get(interview_id)
            if interview_def:
                total_tasks += interview_def.total_tasks

            interview_status = interview_statuses.get(interview_id)
            if interview_status:
                completed_tasks += interview_status.completed
                skipped_tasks += interview_status.skipped
                failed_tasks += interview_status.failed

        # Estimate running from remaining (without reading all task statuses)
        accounted = completed_tasks + skipped_tasks + failed_tasks
        remaining = max(0, total_tasks - accounted)

        return {
            "job_id": job_id,
            "state": job_state.value,
            "total_interviews": job_def.total_interviews,
            "completed_interviews": job_status.completed_interviews,
            "failed_interviews": job_status.failed_interviews,
            "running_interviews": job_def.total_interviews - job_status.finished_count,
            "total_tasks": total_tasks,
            "completed_tasks": completed_tasks,
            "skipped_tasks": skipped_tasks,
            "failed_tasks": failed_tasks,
            "blocked_tasks": 0,
            "pending_tasks": 0,
            "ready_tasks": 0,
            "running_tasks": remaining,
        }

    def get_progress_batch(self, job_ids: list[str]) -> dict[str, dict]:
        """
        Get detailed progress for multiple jobs in a single batch operation.

        Much more efficient than calling get_progress() for each job individually.
        Returns a dict mapping job_id to progress dict (same format as get_progress).
        """
        if not job_ids:
            return {}

        # Batch read all job definitions, statuses, and states
        job_defs = self._jobs.get_definitions_batch(job_ids)
        job_statuses = self._jobs.get_statuses_batch(job_ids)
        job_states = self._jobs.get_states_batch(job_ids)

        # Collect all interview IDs per job
        all_interview_ids_by_job: dict[str, list[str]] = {}
        for job_id in job_ids:
            job_def = job_defs.get(job_id)
            if job_def:
                all_interview_ids_by_job[job_id] = job_def.interview_ids

        # Batch read all interview definitions
        all_interview_defs: dict[str, dict[str, InterviewDefinition | None]] = {}
        for job_id, interview_ids in all_interview_ids_by_job.items():
            if interview_ids:
                all_interview_defs[job_id] = self._interviews.get_definitions_batch(
                    job_id, interview_ids
                )

        # Collect all interview IDs for batch status read
        all_interview_ids = []
        for interview_ids in all_interview_ids_by_job.values():
            all_interview_ids.extend(interview_ids)

        # Batch read all interview statuses
        all_interview_statuses = {}
        if all_interview_ids:
            all_interview_statuses = self._interviews.get_statuses_batch(
                all_interview_ids
            )

        # Collect all task IDs for batch status read
        all_task_ids = []
        task_ids_by_job: dict[str, list[str]] = {}
        for job_id, interview_ids in all_interview_ids_by_job.items():
            job_task_ids = []
            interview_defs = all_interview_defs.get(job_id, {})
            for interview_id in interview_ids:
                interview_def = interview_defs.get(interview_id)
                if interview_def:
                    job_task_ids.extend(interview_def.task_ids)
            task_ids_by_job[job_id] = job_task_ids
            all_task_ids.extend(job_task_ids)

        # Batch read all task statuses
        all_task_statuses = {}
        if all_task_ids:
            all_task_statuses = self._tasks.get_statuses_batch(all_task_ids)

        # Build progress for each job
        results = {}
        for job_id in job_ids:
            job_def = job_defs.get(job_id)
            if job_def is None:
                continue

            job_status = job_statuses.get(job_id)
            job_state = job_states.get(job_id)

            if job_status is None or job_state is None:
                continue

            # Aggregate task counts across all interviews
            total_tasks = 0
            completed_tasks = 0
            skipped_tasks = 0
            failed_tasks = 0
            blocked_tasks = 0
            running_tasks = 0

            interview_ids = all_interview_ids_by_job.get(job_id, [])
            interview_defs = all_interview_defs.get(job_id, {})

            for interview_id in interview_ids:
                interview_def = interview_defs.get(interview_id)
                interview_status = all_interview_statuses.get(interview_id)

                if interview_def:
                    total_tasks += interview_def.total_tasks

                if interview_status:
                    completed_tasks += interview_status.completed
                    skipped_tasks += interview_status.skipped
                    failed_tasks += interview_status.failed
                    blocked_tasks += interview_status.blocked

            # Get ready task count
            ready_tasks = self._tasks.get_ready_count(job_id)

            # Count running tasks from batch-fetched statuses
            job_task_ids = task_ids_by_job.get(job_id, [])
            for task_id in job_task_ids:
                status = all_task_statuses.get(task_id)
                if status and status in (
                    TaskStatus.RUNNING,
                    TaskStatus.RENDERING,
                    TaskStatus.QUEUED,
                ):
                    running_tasks += 1

            # Calculate pending tasks
            accounted = completed_tasks + skipped_tasks + failed_tasks + blocked_tasks
            remaining = total_tasks - accounted
            pending_tasks = max(0, remaining - ready_tasks - running_tasks)

            # Build base progress dict
            base_progress = {
                "job_id": job_id,
                "state": job_state.value,
                "total_interviews": job_def.total_interviews,
                "completed_interviews": job_status.completed_interviews,
                "failed_interviews": job_status.failed_interviews,
                "running_interviews": job_def.total_interviews
                - job_status.finished_count,
                "total_tasks": total_tasks,
                "completed_tasks": completed_tasks,
                "skipped_tasks": skipped_tasks,
                "failed_tasks": failed_tasks,
                "blocked_tasks": blocked_tasks,
                "pending_tasks": pending_tasks,
                "ready_tasks": ready_tasks,
                "running_tasks": running_tasks,
            }

            # Add model-grouped breakdown
            # Collect unique model_ids per job for batch model fetching
            model_ids = set()
            for interview_def in interview_defs.values():
                if interview_def:
                    model_ids.add(interview_def.model_id)

            # Batch read model data for this job
            models = {}
            if model_ids:
                models = self._jobs.get_models_batch(job_id, list(model_ids))

            # Group interviews by (inference_service, model_name, model_id)
            interviews_by_model: dict[tuple[str, str, str], list[str]] = {}
            for interview_id, interview_def in interview_defs.items():
                if interview_def is None:
                    continue

                model_data = models.get(interview_def.model_id)
                if model_data is None:
                    inference_service = "unknown"
                    model_name = interview_def.model_id
                else:
                    inference_service = model_data.get("inference_service") or "unknown"
                    model_name = model_data.get("model") or interview_def.model_id

                key = (inference_service, model_name, interview_def.model_id)
                if key not in interviews_by_model:
                    interviews_by_model[key] = []
                interviews_by_model[key].append(interview_id)

            # Calculate progress for each model group
            by_model = []
            for (
                inference_service,
                model_name,
                model_id,
            ), model_interview_ids in interviews_by_model.items():
                # Aggregate task counts across interviews in this group
                model_total_tasks = 0
                model_completed_tasks = 0
                model_skipped_tasks = 0
                model_failed_tasks = 0
                model_blocked_tasks = 0
                model_running_tasks = 0
                model_completed_interviews = 0
                model_failed_interviews = 0

                for interview_id in model_interview_ids:
                    interview_def = interview_defs.get(interview_id)
                    interview_status = all_interview_statuses.get(interview_id)

                    if interview_def:
                        model_total_tasks += interview_def.total_tasks

                    if interview_status:
                        model_completed_tasks += interview_status.completed
                        model_skipped_tasks += interview_status.skipped
                        model_failed_tasks += interview_status.failed
                        model_blocked_tasks += interview_status.blocked

                    # Count completed/failed interviews
                    if interview_status:
                        total_tasks_for_interview = (
                            interview_def.total_tasks if interview_def else 0
                        )
                        if interview_status.is_done(total_tasks_for_interview):
                            if (
                                interview_status.failed > 0
                                or interview_status.blocked > 0
                            ):
                                model_failed_interviews += 1
                            else:
                                model_completed_interviews += 1

                    # Count running tasks from this interview
                    if interview_def:
                        for task_id in interview_def.task_ids:
                            status = all_task_statuses.get(task_id)
                            if status and status in (
                                TaskStatus.RUNNING,
                                TaskStatus.RENDERING,
                                TaskStatus.QUEUED,
                            ):
                                model_running_tasks += 1

                # Calculate pending tasks for this model group
                model_accounted = (
                    model_completed_tasks
                    + model_skipped_tasks
                    + model_failed_tasks
                    + model_blocked_tasks
                )
                model_remaining = model_total_tasks - model_accounted
                # Note: ready_tasks is job-level, so we approximate
                model_pending_tasks = max(0, model_remaining - model_running_tasks)

                model_total_interviews = len(model_interview_ids)
                model_running_interviews = (
                    model_total_interviews
                    - model_completed_interviews
                    - model_failed_interviews
                )

                by_model.append(
                    {
                        "inference_service": inference_service,
                        "model_name": model_name,
                        "model_id": model_id,
                        "interview_ids": model_interview_ids,
                        "total_interviews": model_total_interviews,
                        "completed_interviews": model_completed_interviews,
                        "failed_interviews": model_failed_interviews,
                        "running_interviews": model_running_interviews,
                        "total_tasks": model_total_tasks,
                        "completed_tasks": model_completed_tasks,
                        "skipped_tasks": model_skipped_tasks,
                        "failed_tasks": model_failed_tasks,
                        "blocked_tasks": model_blocked_tasks,
                        "pending_tasks": model_pending_tasks,
                        "running_tasks": model_running_tasks,
                    }
                )

            base_progress["by_model"] = by_model
            results[job_id] = base_progress

        return results

    def get_first_failed_task(self, job_id: str) -> dict | None:
        """
        Get information about the first failed task in a job.

        Returns:
            Dict with task_id, interview_id, error_type, error_message,
            or None if no failed tasks.
        """
        job_def = self._jobs.get_definition(job_id)
        if job_def is None:
            return None

        for interview_id in job_def.interview_ids:
            interview_def = self._interviews.get_definition(job_id, interview_id)
            if interview_def is None:
                continue

            for task_id in interview_def.task_ids:
                status = self._tasks.get_status(task_id)
                if status == TaskStatus.FAILED:
                    state = self._tasks.get_state(task_id)
                    return {
                        "task_id": task_id,
                        "interview_id": interview_id,
                        "error_type": state.last_error_type or "unknown",
                        "error_message": state.last_error_message or "Unknown error",
                    }

        return None

    def get_error_counts(self, job_id: str) -> dict[str, int]:
        """
        Get counts of errors by type for a job.

        Returns:
            Dict mapping error_type to count, e.g. {"rate_limit": 5, "timeout": 2}
        """
        job_def = self._jobs.get_definition(job_id)
        if job_def is None:
            return {}

        error_counts: dict[str, int] = {}

        for interview_id in job_def.interview_ids:
            interview_def = self._interviews.get_definition(job_id, interview_id)
            if interview_def is None:
                continue

            for task_id in interview_def.task_ids:
                status = self._tasks.get_status(task_id)
                if status == TaskStatus.FAILED:
                    state = self._tasks.get_state(task_id)
                    error_type = state.last_error_type or "unknown"
                    error_counts[error_type] = error_counts.get(error_type, 0) + 1

        return error_counts

    def get_error_details(self, job_id: str) -> list[dict]:
        """
        Get detailed information about all failed tasks for a job.

        Returns:
            List of dicts with full error details for each failed task:
            - task_id: The task identifier
            - interview_id: The interview this task belongs to
            - question_name: The question being asked
            - model_id: The model being used
            - error_type: Classification of the error
            - error_message: Full error message
            - attempts: Dict of error_type -> attempt count
        """
        job_def = self._jobs.get_definition(job_id)
        if job_def is None:
            return []

        errors = []

        for interview_id in job_def.interview_ids:
            interview_def = self._interviews.get_definition(job_id, interview_id)
            if interview_def is None:
                continue

            for task_id in interview_def.task_ids:
                status = self._tasks.get_status(task_id)
                if status == TaskStatus.FAILED:
                    state = self._tasks.get_state(task_id)
                    task_def = self._tasks.get_definition(job_id, interview_id, task_id)

                    error_info = {
                        "task_id": task_id,
                        "interview_id": interview_id,
                        "question_name": task_def.question_name if task_def else None,
                        "model_id": task_def.model_id if task_def else None,
                        "error_type": state.last_error_type or "unknown",
                        "error_message": state.last_error_message or "Unknown error",
                        "attempts": state.attempts,
                    }

                    if task_def is not None:
                        failed_answer = self._answers.get(
                            job_id, interview_id, task_def.question_name
                        )
                        if failed_answer is not None:
                            error_info["response_context"] = {
                                "raw_model_response": failed_answer.raw_model_response,
                                "generated_tokens": failed_answer.generated_tokens,
                                "system_prompt": failed_answer.system_prompt,
                                "user_prompt": failed_answer.user_prompt,
                                "validated": failed_answer.validated,
                            }

                    errors.append(error_info)

        return errors

    def get_results(self, job_id: str) -> list[dict]:
        """
        Get results for all completed interviews.

        Returns a list of result dicts, one per interview.
        """
        job_def = self._jobs.get_definition(job_id)
        if job_def is None:
            raise ValueError(f"Job {job_id} not found")

        results = []
        for interview_id in job_def.interview_ids:
            interview_def = self._interviews.get_definition(job_id, interview_id)
            interview_state = self._interviews.get_state(interview_id)

            if interview_def is None:
                continue

            # Get all answers for this interview
            answers = self._answers.get_all_for_interview(job_id, interview_id)

            result = {
                "interview_id": interview_id,
                "scenario_id": interview_def.scenario_id,
                "agent_id": interview_def.agent_id,
                "model_id": interview_def.model_id,
                "state": interview_state.value,
                "answers": {a.question_name: a.answer for a in answers},
            }
            results.append(result)

        return results

    def build_edsl_result(
        self,
        job_id: str,
        interview_id: str,
        job_def: "JobDefinition | None" = None,
        survey: "Survey | None" = None,
        interview_def: "InterviewDefinition | None" = None,
        all_object_data: dict | None = None,
        questions_data: dict | None = None,
        prefetched_answers: dict | None = None,
        indices: dict | None = None,
        task_statuses_by_question: dict | None = None,
        _timing: dict | None = None,
    ) -> Any:
        """
        Build an EDSL Result object from a completed interview.

        This method mirrors EDSL's ResultFromInterview.convert() to ensure
        the Result object has all the expected fields.

        Args:
            job_id: The job ID
            interview_id: The interview ID
            job_def: Optional pre-fetched job definition to avoid duplicate DB calls
            survey: Optional pre-fetched survey to avoid duplicate DB calls
            interview_def: Optional pre-fetched interview definition
            all_object_data: Optional pre-fetched agent/scenario/model data
            questions_data: Optional pre-fetched questions data
            _timing: Optional dict to collect timing data

        Returns an edsl.results.Result object.
        """
        import time as _time

        # Use pre-fetched interview_def if available, otherwise fetch
        if interview_def is None:
            _t = _time.time()
            interview_def = self._interviews.get_definition(job_id, interview_id)
            if _timing is not None:
                _timing["get_interview_def"] = (
                    _timing.get("get_interview_def", 0) + (_time.time() - _t) * 1000
                )
        if interview_def is None:
            raise ValueError(f"Interview {interview_id} not found")

        if indices is None:
            indices = interview_def.indices

        # Use pre-fetched object data if available, otherwise fetch
        if all_object_data is not None:
            agent_data = all_object_data.get(
                f"job:{job_id}:agent:{interview_def.agent_id}"
            )
            scenario_data = all_object_data.get(
                f"job:{job_id}:scenario:{interview_def.scenario_id}"
            )
            model_data = all_object_data.get(
                f"job:{job_id}:model:{interview_def.model_id}"
            )
        else:
            keys_to_fetch = [
                f"job:{job_id}:agent:{interview_def.agent_id}",
                f"job:{job_id}:scenario:{interview_def.scenario_id}",
                f"job:{job_id}:model:{interview_def.model_id}",
            ]
            _t = _time.time()
            batch_data = self._storage.batch_read_persistent(keys_to_fetch)
            if _timing is not None:
                _timing["batch_read_agent_scenario_model"] = (
                    _timing.get("batch_read_agent_scenario_model", 0)
                    + (_time.time() - _t) * 1000
                )
            agent_data = batch_data.get(f"job:{job_id}:agent:{interview_def.agent_id}")
            scenario_data = batch_data.get(
                f"job:{job_id}:scenario:{interview_def.scenario_id}"
            )
            model_data = batch_data.get(f"job:{job_id}:model:{interview_def.model_id}")

        _t = _time.time()
        agent = Agent.from_dict(agent_data) if agent_data else Agent()
        scenario = Scenario.from_dict(scenario_data) if scenario_data else Scenario()
        model = LanguageModel.from_dict(model_data) if model_data else None
        if _timing is not None:
            _timing["deserialize_agent_scenario_model"] = (
                _timing.get("deserialize_agent_scenario_model", 0)
                + (_time.time() - _t) * 1000
            )

        # Use pre-fetched questions_data if available, otherwise fetch
        question_names = []
        if questions_data is None and job_def and job_def.question_ids:
            _t = _time.time()
            questions_data = self._jobs.get_questions_batch(
                job_id, job_def.question_ids
            )
            if _timing is not None:
                _timing["get_questions_batch"] = (
                    _timing.get("get_questions_batch", 0) + (_time.time() - _t) * 1000
                )

        if job_def and job_def.question_ids and questions_data:
            for q_id in job_def.question_ids:
                q_data = questions_data.get(q_id)
                if q_data:
                    question_names.append(q_data.get("question_name", q_id))

        # Get answers - use prefetched if available, otherwise fetch
        _t = _time.time()
        if prefetched_answers is not None:
            # Use pre-fetched answers (batch fetched by caller)
            answers = list(prefetched_answers.values())
        elif question_names:
            # Fetch answers using known question names (avoids Redis SCAN)
            answers_dict = self._answers.get_for_interview(
                job_id, interview_id, question_names
            )
            answers = list(answers_dict.values())
        else:
            # Fallback to SCAN if no question names available
            answers = self._answers.get_all_for_interview(job_id, interview_id)
        if _timing is not None:
            _timing["get_answers"] = (
                _timing.get("get_answers", 0) + (_time.time() - _t) * 1000
            )

        # Build the answer dict (matches EDSL's answer_dict structure)
        # Include None for failed/skipped questions so all questions appear in results
        _t_dicts = _time.time()
        answer_by_name = {a.question_name: a for a in answers}
        answer_dict = {a.question_name: a.answer for a in answers}
        for qname in question_names:
            if qname not in answer_dict:
                answer_dict[qname] = None

        # Build prompt dict (matches EDSL's prompt_dictionary structure)
        from edsl.prompts import Prompt

        _t_prompts = _time.time()
        prompt_dict = {}
        for a in answers:
            prompt_dict[f"{a.question_name}_user_prompt"] = Prompt(
                text=a.user_prompt or ""
            )
            prompt_dict[f"{a.question_name}_system_prompt"] = Prompt(
                text=a.system_prompt or ""
            )
        if _timing is not None:
            _timing["build_prompt_objects"] = (
                _timing.get("build_prompt_objects", 0)
                + (_time.time() - _t_prompts) * 1000
            )

        # Build raw_model_response dict (matches EDSL's raw_model_results_dictionary)
        raw_model_response_dict = {}
        for a in answers:
            raw_model_response_dict[f"{a.question_name}_raw_model_response"] = (
                a.raw_model_response
            )
            from ..language_models.response_metadata import response_metadata

            raw_model_response_dict[f"{a.question_name}_response_metadata"] = {
                **response_metadata(a.raw_model_response),
                **(a.response_metadata or {}),
            }
            raw_model_response_dict[f"{a.question_name}_input_tokens"] = a.input_tokens
            raw_model_response_dict[f"{a.question_name}_output_tokens"] = (
                a.output_tokens
            )
            raw_model_response_dict[f"{a.question_name}_thinking_tokens"] = getattr(
                a, "thinking_tokens", None
            )
            raw_model_response_dict[
                f"{a.question_name}_input_price_per_million_tokens"
            ] = a.input_price_per_million_tokens
            raw_model_response_dict[
                f"{a.question_name}_output_price_per_million_tokens"
            ] = a.output_price_per_million_tokens
            # Calculate cost and one_usd_buys like EDSL does
            # Thinking tokens are charged at the output token rate
            total_cost = None
            if a.input_tokens is not None and a.output_tokens is not None:
                input_price = a.input_price_per_million_tokens or 0
                output_price = a.output_price_per_million_tokens or 0
                thinking = getattr(a, "thinking_tokens", None) or 0
                total_cost = (input_price / 1_000_000 * a.input_tokens) + (
                    output_price / 1_000_000 * (a.output_tokens + thinking)
                )
            raw_model_response_dict[f"{a.question_name}_cost"] = total_cost
            one_usd_buys = (
                "NA" if total_cost is None or total_cost == 0 else 1.0 / total_cost
            )
            raw_model_response_dict[f"{a.question_name}_one_usd_buys"] = one_usd_buys

        # Build generated_tokens dict (matches EDSL's generated_tokens_dict)
        generated_tokens_dict = {}
        for a in answers:
            generated_tokens_dict[f"{a.question_name}_generated_tokens"] = (
                a.generated_tokens
            )

        # Build comments dict (matches EDSL's comments_dict)
        comments_dict = {}
        for a in answers:
            comments_dict[f"{a.question_name}_comment"] = a.comment

        # Build reasoning_summaries dict (matches EDSL's reasoning_summaries_dict)
        reasoning_summaries_dict = {}
        for a in answers:
            reasoning_summaries_dict[f"{a.question_name}_reasoning_summary"] = (
                a.reasoning_summary
            )

        # Build cache_used dict (matches EDSL's cache_used_dictionary)
        cache_used_dict = {a.question_name: a.cached for a in answers}

        # Build cache_keys dict (matches EDSL's cache_keys)
        cache_keys = {a.question_name: a.cache_key for a in answers}

        # Build validated dict (matches EDSL's validated_dict)
        validated_dict = {}
        for a in answers:
            validated_dict[f"{a.question_name}_validated"] = a.validated
            if a.answer_source is not None:
                validated_dict[f"{a.question_name}_answer_source"] = a.answer_source

        missing = set(question_names) - {a.question_name for a in answers}
        if missing:
            task_defs = self._tasks.get_definitions_batch(
                job_id, interview_id, interview_def.task_ids
            )
            for task_id, task_def in task_defs.items():
                if task_def is None or task_def.question_name not in missing:
                    continue
                state = self._tasks.get_state(task_id)
                metadata = {"task_status": state.status.value}
                if state.status in (TaskStatus.SKIPPED, TaskStatus.BLOCKED):
                    metadata["provider_calls_attempted"] = 0
                if state.status in (
                    TaskStatus.FAILED,
                    TaskStatus.BLOCKED,
                    TaskStatus.COMPLETED,
                ):
                    metadata["failure"] = {
                        "stage": (
                            "scheduling"
                            if state.status is TaskStatus.BLOCKED
                            else "execution"
                        ),
                        "code": (
                            state.last_error_type or "MISSING_ANSWER_RECORD"
                        ).upper(),
                        "message": state.last_error_message
                        or "No stored answer record for a finished task",
                        "retry_count": max(0, sum(state.attempts.values()) - 1),
                    }
                    validated_dict[f"{task_def.question_name}_validated"] = False
                raw_model_response_dict[
                    f"{task_def.question_name}_response_metadata"
                ] = metadata

        distribution_dict = {
            a.question_name: a.distribution
            for a in answers
            if a.distribution is not None
        }
        resolution_draw_dict = {
            a.question_name: a.resolution_draw
            for a in answers
            if a.resolution_draw is not None
        }
        resolution_seed_dict = {
            a.question_name: a.resolution_seed
            for a in answers
            if a.resolution_seed is not None
        }
        resolution_method_dict = {
            a.question_name: a.resolution_method
            for a in answers
            if a.resolution_method is not None
        }

        if _timing is not None:
            _timing["build_dicts"] = (
                _timing.get("build_dicts", 0) + (_time.time() - _t_dicts) * 1000
            )

        # Get survey and question attributes
        # Use passed job_def if available, otherwise fetch
        if job_def is None:
            _t = _time.time()
            job_def = self._jobs.get_definition(job_id)
            if _timing is not None:
                _timing["get_job_def"] = (
                    _timing.get("get_job_def", 0) + (_time.time() - _t) * 1000
                )
        question_to_attributes = {}

        # Use passed survey if available, otherwise fetch from DB
        if survey is None:
            _t = _time.time()
            survey_data = self._jobs.get_survey(job_id)
            if _timing is not None:
                _timing["get_survey"] = (
                    _timing.get("get_survey", 0) + (_time.time() - _t) * 1000
                )

            _t = _time.time()
            if survey_data:
                survey = self._survey_cache.get(survey_data)
            if _timing is not None:
                _timing["deserialize_survey"] = (
                    _timing.get("deserialize_survey", 0) + (_time.time() - _t) * 1000
                )

        # Build question_to_attributes from already-fetched questions_data
        # Get per-interview option permutations (for questions_to_randomize)
        _t_qattr = _time.time()
        option_permutations = (
            interview_def.question_option_permutations
            if interview_def and hasattr(interview_def, "question_option_permutations")
            else {}
        )
        option_randomizations = (
            interview_def.question_option_randomizations
            if interview_def and hasattr(interview_def, "question_option_randomizations")
            else {}
        )
        item_randomization_seeds = (
            interview_def.question_item_randomization_seeds
            if interview_def
            and hasattr(interview_def, "question_item_randomization_seeds")
            else {}
        )
        if job_def and job_def.question_ids and questions_data:
            for q_id in job_def.question_ids:
                q_data = questions_data.get(q_id)
                if q_data:
                    q_name = q_data.get("question_name", q_id)
                    # A skipped question has no displayed sample to reconstruct.
                    q_options = None
                    if (
                        "sample_size" not in option_randomizations.get(q_name, {})
                        or q_name in answer_by_name
                    ):
                        q_options = self._resolve_interview_options(
                            q_data, interview_def, answer_dict, scenario, strict=False
                        )
                    question_to_attributes[q_name] = {
                        "question_text": q_data.get("question_text", ""),
                        "question_type": q_data.get("question_type", ""),
                        "question_options": q_options,
                        **(
                            {
                                "question_items": self._resolve_question_items(
                                    q_data,
                                    answer_dict,
                                    scenario,
                                    item_randomization_seeds.get(q_name),
                                )
                            }
                            if "question_items" in q_data
                            else {}
                        ),
                    }
        # Prefer answer-associated presentation over a reconstruction from the
        # final answers/scenario. Shared-state options may have changed since
        # presentation, and template resolution here has no historical view.
        from copy import deepcopy

        for answer in answers:
            captured = answer.question_presentation
            if captured is not None:
                attributes = question_to_attributes.setdefault(answer.question_name, {})
                attributes.update(deepcopy(captured["attributes"]))
                attributes["presentation"] = deepcopy(
                    {
                        key: value
                        for key, value in captured.items()
                        if key != "attributes"
                    }
                )
        if _timing is not None:
            _timing["build_question_attrs"] = (
                _timing.get("build_question_attrs", 0)
                + (_time.time() - _t_qattr) * 1000
            )

        # Get iteration from interview definition
        iteration = (
            interview_def.iteration if hasattr(interview_def, "iteration") else 0
        )

        randomized_option_names = set(option_permutations) | set(option_randomizations)
        option_orders = {}
        for name in randomized_option_names:
            options = question_to_attributes.get(name, {}).get("question_options")
            if isinstance(options, list):
                option_orders[name] = options
        scale_directions = getattr(interview_def, "scale_directions", {}) or {}
        scale_direction_seeds = (
            getattr(interview_def, "scale_direction_seeds", {}) or {}
        )
        matrix_row_orders = {
            name: question_to_attributes.get(name, {}).get("question_items")
            for name in item_randomization_seeds
            if question_to_attributes.get(name, {}).get("question_items") is not None
        }
        completion_order = sorted(answers, key=lambda a: a.created_at)
        scale_randomized_questions = set(scale_directions)
        ordinary_option_randomized_questions = (
            set(option_orders) - scale_randomized_questions
        )
        randomized_questions = (
            set(option_orders)
            | set(option_randomizations)
            | set(matrix_row_orders)
            | scale_randomized_questions
        )
        sampling_policy = getattr(survey, "question_sampling", None)
        sampled_questions = list(
            getattr(interview_def, "sampled_questions", []) or []
        )
        unselected_questions = list(
            getattr(interview_def, "unselected_questions", []) or []
        )
        unselected_set = set(unselected_questions)
        randomization = {
            "schema_version": 1,
            "design_version": 1,
            "assignment_id": (getattr(interview_def, "randomization_assignment_id", None)
                              or getattr(interview_def, "question_sampling_assignment_id", None)
                              or interview_id),
            "assignment_unit": "respondent_scenario_iteration" if (sampling_policy is not None or getattr(interview_def, "question_order", [])) else "interview",
            "sampling_policy": sampling_policy,
            "sample_size": sampling_policy["sample_size"] if sampling_policy is not None else None,
            "required_questions": list(sampling_policy["required_questions"]) if sampling_policy is not None else [],
            "sampled_questions": sampled_questions,
            "unselected_questions": unselected_questions,
            "sampling_seed": getattr(interview_def, "question_sampling_seed", None),
            "option_orders": option_orders,
            "matrix_row_orders": matrix_row_orders,
            "scale_directions": dict(scale_directions),
            "scale_direction_seeds": dict(scale_direction_seeds),
            "scale_direction_assignment_id": getattr(
                interview_def, "scale_direction_assignment_id", None
            ),
            "scale_direction_assignment_unit": (
                "agent_scenario_iteration" if scale_directions else None
            ),
            "option_seeds": {
                name: draw["seed"] for name, draw in option_randomizations.items()
            },
            "matrix_row_seeds": dict(item_randomization_seeds),
            "planned_question_order": list(
                getattr(interview_def, "question_order", []) or []
            ),
            "question_order_seeds": dict(
                getattr(interview_def, "question_order_seeds", {}) or {}
            ),
            "question_order_blocks": dict(
                getattr(interview_def, "question_order_blocks", {}) or {}
            ),
            "policies": {
                name: [
                    policy
                    for applies, policy in (
                        (
                            name in ordinary_option_randomized_questions
                            or name in option_randomizations,
                            "randomized_option_order",
                        ),
                        (
                            name in scale_randomized_questions,
                            "randomized_scale_direction",
                        ),
                        (
                            "sample_size" in option_randomizations.get(name, {}),
                            "sampled_options",
                        ),
                        (name in matrix_row_orders, "randomized_matrix_row_order"),
                    )
                    if applies
                ]
                for name in randomized_questions
            },
            "exposure_order": [a.question_name for a in completion_order],
            "exposure_order_basis": "answer_completion_time",
            "exposure_events": {
                name: {
                    "presented": (
                        False
                        if name in unselected_set
                        or (task_statuses_by_question or {}).get(name)
                        == TaskStatus.SKIPPED
                        else (
                            bool(
                                answer_by_name[name].system_prompt
                                or answer_by_name[name].user_prompt
                            )
                            if name in answer_by_name
                            else None
                        )
                    ),
                    "answered": name in answer_by_name,
                    "answered_at": (
                        answer_by_name[name].created_at.isoformat()
                        if name in answer_by_name
                        else None
                    ),
                }
                for name in question_to_attributes
            },
        }
        treatment_assignment = getattr(interview_def, "treatment_assignment", None)
        if treatment_assignment is not None:
            randomization["treatment_assignment"] = {
                **treatment_assignment,
            }
            exposure_questions = list(
                treatment_assignment.get("exposure_questions", [])
            )
            exposed_questions = [
                name
                for name in exposure_questions
                if randomization["exposure_events"].get(name, {}).get("presented")
                is True
            ]
            unknown_questions = [
                name
                for name in exposure_questions
                if randomization["exposure_events"].get(name, {}).get("presented")
                is None
            ]
            if not exposure_questions or unknown_questions:
                treatment_exposed = None
            else:
                treatment_exposed = bool(exposed_questions)
            randomization["treatment_exposure"] = {
                "questions": exposure_questions,
                "exposed_questions": exposed_questions,
                "exposed": treatment_exposed,
            }
        randomization["not_presented_questions"] = [
            name
            for name, event in randomization["exposure_events"].items()
            if event["presented"] is False
        ]

        _t = _time.time()
        result = Result(
            agent=agent,
            scenario=scenario,
            model=model,
            iteration=iteration,
            answer=answer_dict,
            prompt=prompt_dict,
            raw_model_response=raw_model_response_dict,
            survey=survey,
            generated_tokens=generated_tokens_dict,
            comments_dict=comments_dict,
            reasoning_summaries_dict=reasoning_summaries_dict,
            cache_used_dict=cache_used_dict,
            cache_keys=cache_keys,
            validated_dict=validated_dict,
            question_to_attributes=question_to_attributes,
            indices=indices,
            distribution=distribution_dict,
            resolution_draw=resolution_draw_dict,
            resolution_seed=resolution_seed_dict,
            resolution_method=resolution_method_dict,
            randomization=randomization,
        )

        # Set interview_hash for compatibility with EDSL's Interview-based results.
        # Compute a deterministic hash from the same components Interview.__hash__ uses.
        _t_hash = _time.time()
        from edsl.utilities.utilities import dict_hash

        hash_data = {
            "agent": (
                agent.to_dict(add_edsl_version=False)
                if hasattr(agent, "to_dict")
                else {}
            ),
            "scenario": (
                scenario.to_dict(add_edsl_version=False)
                if hasattr(scenario, "to_dict")
                else {}
            ),
            "model": (
                model.to_dict(add_edsl_version=False)
                if model and hasattr(model, "to_dict")
                else {}
            ),
            "iteration": iteration,
        }
        result.interview_hash = dict_hash(hash_data)

        if _timing is not None:
            _timing["create_result_object"] = (
                _timing.get("create_result_object", 0) + (_time.time() - _t) * 1000
            )
            _timing["interview_hash"] = (
                _timing.get("interview_hash", 0) + (_time.time() - _t_hash) * 1000
            )

        return result

    def build_edsl_results(
        self,
        job_id: str,
        job_def: "JobDefinition | None" = None,
        _timing: dict | None = None,
    ) -> Any:
        """
        Build an EDSL Results object from all completed interviews.

        Args:
            job_id: The job ID
            job_def: Optional pre-fetched job definition to avoid duplicate DB calls
            _timing: Optional dict to collect timing data

        Returns an edsl.results.Results object.
        """
        import time as _time

        # Use passed job_def if available, otherwise fetch
        if job_def is None:
            _t = _time.time()
            job_def = self._jobs.get_definition(job_id)
            if _timing is not None:
                _timing["get_job_def"] = (_time.time() - _t) * 1000
        if job_def is None:
            raise ValueError(f"Job {job_id} not found")

        # =====================================================================
        # BATCH PREFETCH: Fetch all data in 2 DB calls instead of 4
        # =====================================================================

        # DB CALL 1: Fetch survey + interview_defs + questions in ONE batch
        _t = _time.time()
        keys_batch1 = [f"job:{job_id}:survey"]
        for iid in job_def.interview_ids:
            keys_batch1.append(f"job:{job_id}:interview:{iid}")
        for qid in job_def.question_ids or []:
            keys_batch1.append(f"job:{job_id}:question:{qid}")

        batch1_data = self._storage.batch_read_persistent(keys_batch1)
        if _timing is not None:
            _timing["db_call_1_survey_interviews_questions"] = (
                _time.time() - _t
            ) * 1000

        # Parse survey from batch1
        _t = _time.time()
        survey_data = batch1_data.get(f"job:{job_id}:survey")
        survey = self._survey_cache.get(survey_data) if survey_data else None
        if _timing is not None:
            _timing["deserialize_survey"] = (_time.time() - _t) * 1000

        # Parse interview_defs from batch1
        _t = _time.time()
        interview_defs = {}
        for iid in job_def.interview_ids:
            data = batch1_data.get(f"job:{job_id}:interview:{iid}")
            if data:
                interview_defs[iid] = InterviewDefinition.from_dict(iid, job_id, data)
            else:
                interview_defs[iid] = None
        if _timing is not None:
            _timing["deserialize_interview_defs"] = (_time.time() - _t) * 1000

        # Parse questions_data from batch1
        questions_data = {}
        for qid in job_def.question_ids or []:
            questions_data[qid] = batch1_data.get(f"job:{job_id}:question:{qid}")

        # Collect unique agent/scenario/model IDs from interview_defs
        agent_ids = set()
        scenario_ids = set()
        model_ids = set()
        for interview_def in interview_defs.values():
            if interview_def:
                agent_ids.add(interview_def.agent_id)
                scenario_ids.add(interview_def.scenario_id)
                model_ids.add(interview_def.model_id)

        # DB CALL 2: Fetch ALL agent/scenario/model data
        _t = _time.time()
        keys_batch2 = []
        for aid in agent_ids:
            keys_batch2.append(f"job:{job_id}:agent:{aid}")
        for sid in scenario_ids:
            keys_batch2.append(f"job:{job_id}:scenario:{sid}")
        for mid in model_ids:
            keys_batch2.append(f"job:{job_id}:model:{mid}")
        all_object_data = (
            self._storage.batch_read_persistent(keys_batch2) if keys_batch2 else {}
        )
        if _timing is not None:
            _timing["db_call_2_agent_scenario_model"] = (_time.time() - _t) * 1000

        # DB CALL 3: Batch fetch ALL interview states (1 Redis call instead of N)
        _t = _time.time()
        interview_states = self._interviews.get_states_batch(job_def.interview_ids)
        if _timing is not None:
            _timing["get_interview_states"] = (_time.time() - _t) * 1000

        # Determine which interviews are completed
        completed_interview_ids = [
            iid
            for iid in job_def.interview_ids
            if interview_states.get(iid)
            in (InterviewState.COMPLETED, InterviewState.COMPLETED_WITH_FAILURES)
        ]

        # DB CALL 4: Batch fetch ALL answers for completed interviews (1 Redis call instead of N)
        _t = _time.time()
        question_names = []
        if job_def.question_ids and questions_data:
            for q_id in job_def.question_ids:
                q_data = questions_data.get(q_id)
                if q_data:
                    question_names.append(q_data.get("question_name", q_id))

        all_answers = {}
        if completed_interview_ids and question_names:
            all_answers = self._answers.get_for_interviews_batch(
                job_id, completed_interview_ids, question_names
            )
        if _timing is not None:
            _timing["get_answers_batch"] = (_time.time() - _t) * 1000

        # A completed task must have a stored Answer, even when the answer value
        # itself is legitimately None.  Treat a missing record as runner data
        # loss instead of silently turning it into a successful null response.
        task_interview_map = {
            task_id: interview_id
            for interview_id in completed_interview_ids
            for task_id in (
                interview_defs[interview_id].task_ids
                if interview_defs.get(interview_id)
                else []
            )
        }
        task_statuses = self._tasks.get_statuses_batch(list(task_interview_map))
        task_definitions = self._tasks.get_definitions_flat_batch(
            job_id, task_interview_map
        )
        missing_completed_answers: list[dict[str, str]] = []
        for task_id, interview_id in task_interview_map.items():
            if task_statuses.get(task_id) != TaskStatus.COMPLETED:
                continue
            task_definition = task_definitions.get(task_id)
            if task_definition is None:
                continue
            if task_definition.question_name not in all_answers.get(interview_id, {}):
                missing_completed_answers.append(
                    {
                        "interview_id": interview_id,
                        "question_name": task_definition.question_name,
                        "task_id": task_id,
                    }
                )

        # =====================================================================
        # BUILD RESULTS: Use pre-fetched data (no more DB calls in loop)
        # =====================================================================

        # Build index maps for agent/scenario/model position indices
        agent_index_map = {aid: i for i, aid in enumerate(job_def.agent_ids)}
        scenario_index_map = {sid: i for i, sid in enumerate(job_def.scenario_ids)}
        model_index_map = {mid: i for i, mid in enumerate(job_def.model_ids)}

        result_list = []
        _t_loop = _time.time()
        for interview_id in completed_interview_ids:
            # Pass all pre-fetched data to avoid DB calls inside build_edsl_result
            interview_def = interview_defs.get(interview_id)
            interview_answers = all_answers.get(interview_id, {})

            # Compute indices for this interview
            indices = None
            if interview_def:
                indices = interview_def.indices or {
                    "agent": agent_index_map.get(interview_def.agent_id, 0),
                    "scenario": scenario_index_map.get(interview_def.scenario_id, 0),
                    "model": model_index_map.get(interview_def.model_id, 0),
                }

            result = self.build_edsl_result(
                job_id,
                interview_id,
                job_def=job_def,
                survey=survey,
                interview_def=interview_def,
                all_object_data=all_object_data,
                questions_data=questions_data,
                prefetched_answers=interview_answers,
                indices=indices,
                task_statuses_by_question={
                    task_definitions[task_id].question_name: task_statuses.get(task_id)
                    for task_id in (interview_def.task_ids if interview_def else [])
                    if task_id in task_definitions
                },
                _timing=_timing,
            )
            result_list.append(result)
        if _timing is not None:
            _timing["build_results_loop_total"] = (_time.time() - _t_loop) * 1000

        # Sort results to match the old system's ordering:
        # agent-major, then scenario, then model, then iteration.
        if not job_def.preserve_interview_order:
            result_list.sort(
                key=lambda r: (
                    r.indices.get("agent", 0) if r.indices else 0,
                    r.indices.get("scenario", 0) if r.indices else 0,
                    r.indices.get("model", 0) if r.indices else 0,
                    r.data.get("iteration", 0),
                )
            )

        # Create the Results object
        _t = _time.time()
        from ..tasks import TaskHistory

        errors_by_interview: dict[str, dict[str, list[dict]]] = {}
        for missing in missing_completed_answers:
            question_name = missing["question_name"]
            task_id = missing["task_id"]
            exception_entry = {
                "exception": {
                    "type": "MissingCompletedTaskAnswerError",
                    "module": "edsl.runner",
                    "message": (
                        f"Task {task_id} was marked completed but no stored answer "
                        f"was found for question {question_name}."
                    ),
                    "traceback": "",
                },
                "invigilator": None,
                "additional_data": {"task_id": task_id},
            }
            errors_by_interview.setdefault(missing["interview_id"], {}).setdefault(
                question_name, []
            ).append(exception_entry)
        for error in self.get_error_details(job_id):
            question_name = error.get("question_name") or "unknown"
            exception_entry = {
                "exception": {
                    "type": error.get("error_type") or "Exception",
                    "module": "edsl.runner",
                    "message": error.get("error_message") or "Unknown error",
                    "traceback": f"Exception: {error.get('error_message') or 'Unknown error'}",
                },
                "invigilator": None,
                "additional_data": {
                    "attempts": error.get("attempts", {}),
                    "response_context": error.get("response_context"),
                },
            }
            errors_by_interview.setdefault(error["interview_id"], {}).setdefault(
                question_name, []
            ).append(exception_entry)

        task_history = TaskHistory.from_dict(
            {
                "interviews": [
                    {
                        "id": interview_id,
                        "type": "InterviewReference",
                        "exceptions": exceptions,
                        "task_status_logs": {},
                    }
                    for interview_id, exceptions in errors_by_interview.items()
                ]
            }
        )
        shared_state = self.shared_state_results(job_id)
        results = Results(
            survey=survey,
            data=result_list,
            task_history=task_history,
            total_results=job_def.total_interviews,
            shared_state=shared_state,
        )
        if _timing is not None:
            _timing["create_results_object"] = (_time.time() - _t) * 1000

        return results

    def _publish_shared_state_results(self, job_id):
        if not self._distributed:
            return
        if self._jobs.get_state(job_id) not in (
            JobState.COMPLETED,
            JobState.COMPLETED_WITH_FAILURES,
        ):
            return
        if self._storage.read_persistent(f"job:{job_id}:shared_state"):
            self.shared_state_results(job_id)

    def shared_state_results(self, job_id):
        """Export state provenance from durable bindings, including in a fresh writer."""
        from types import SimpleNamespace
        from ..sharedstate.model import SharedState

        record = self._storage.read_persistent(f"job:{job_id}:shared_state") or {}
        for state_id, data in record.items():
            self._state_binding(
                job_id,
                SimpleNamespace(
                    state_id=state_id,
                    definition=SharedState.from_dict(data["definition"]),
                ),
            )
        state_bindings = []
        for (bound_job_id, state_id), binding in self._local_state_bindings.items():
            if bound_job_id != job_id:
                continue
            checkpoint = self._state_checkpoints[(bound_job_id, state_id)]
            events = binding.history(after_sequence=checkpoint)
            scopes = []
            for event in events:
                if event["scope"] not in scopes:
                    scopes.append(event["scope"])
            state_bindings.append(
                {
                    "state_id": state_id,
                    "definition": binding.state_map.definition.to_dict(),
                    "entry_snapshots": [
                        binding.snapshot(scope, at_sequence=checkpoint).__dict__
                        for scope in scopes
                    ],
                    "events": events,
                    "exit_snapshots": [
                        binding.snapshot(scope).__dict__ for scope in scopes
                    ],
                }
            )
        result = {"version": 1, "bindings": state_bindings} if state_bindings else None
        if result is not None and self._distributed:
            self._storage.write_persistent(f"job:{job_id}:shared_state_results", result)
        return result

    # =========================================================================
    # Helper Methods
    # =========================================================================

    def _realize_question_sample(
        self,
        survey: Any,
        questions: list,
        samples_by_unit: dict[
            tuple[int, int, int], tuple[int, list[str], list[str]]
        ],
        assignment_unit: tuple[int, int, int],
    ) -> tuple[list[str], list[str], int | None]:
        """Draw an exact-size sample once per respondent/scenario/iteration unit."""
        policy = getattr(survey, "question_sampling", None)
        if policy is None:
            return [], [], None
        if assignment_unit not in samples_by_unit:
            eligible = list(policy["eligible_questions"])
            required = set(policy["required_questions"])
            seed = random.getrandbits(64)
            optional = [name for name in eligible if name not in required]
            chosen = set(required)
            chosen.update(
                random.Random(seed).sample(
                    optional, policy["sample_size"] - len(required)
                )
            )
            sampled = [name for name in eligible if name in chosen]
            unselected = [name for name in eligible if name not in chosen]
            samples_by_unit[assignment_unit] = (seed, sampled, unselected)

        seed, sampled, unselected = samples_by_unit[assignment_unit]
        return list(sampled), list(unselected), seed
    def _realize_question_order(
        self, survey: Any, questions: list,
        seeds_by_unit: dict[tuple[int, int, int], int],
        assignment_unit: tuple[int, int, int],
    ) -> tuple[list[str], dict[str, int]]:
        """Draw and persist one independent permutation per declared order block."""
        blocks = (getattr(survey, "question_order", {}) or {}).get("blocks", [])
        if not blocks:
            return [], {}
        names = [self._get_question_name(q) for q in questions]
        seeds_by_unit.setdefault(assignment_unit, random.getrandbits(64))
        seed = seeds_by_unit[assignment_unit]
        order = list(names)
        block_seeds = {}
        for block in blocks:
            block_seed = int.from_bytes(hashlib.sha256(f"question-order-v1:{seed}:{block['name']}".encode()).digest()[:8], "big")
            block_seeds[block["name"]] = block_seed
            available = [name for name in block["questions"] if name in order]
            permutation = list(available)
            random.Random(block_seed).shuffle(permutation)
            positions = [order.index(name) for name in available]
            for position, name in zip(positions, permutation):
                order[position] = name
        return order, block_seeds

    def _extract_dag(self, survey: Any) -> dict[str, set[str]]:
        """Extract the dependency DAG from an EDSL Survey.

        The DAG includes dependencies from:
        - Memory plan (prior questions referenced)
        - Skip logic rules (questions that may be skipped based on prior answers)
        - Piping (questions that reference prior answers in their text)
        """
        # survey.dag() is a method that returns a DAG combining memory, rules, and piping
        # The DAG uses question indices as keys, which we need to convert to names
        if hasattr(survey, "dag"):
            # Call the method to get the DAG
            raw_dag = survey.dag()  # Returns index-based DAG like {1: {0}, 2: {0}}

            # Build index-to-name mapping
            index_to_name = {}
            for i, q in enumerate(survey.questions):
                index_to_name[i] = q.question_name

            # Convert index-based DAG to name-based DAG
            dag = {}
            for child_idx, parent_indices in raw_dag.items():
                if child_idx in index_to_name:
                    child_name = index_to_name[child_idx]
                    parent_names = set()
                    for parent_idx in parent_indices:
                        if parent_idx in index_to_name:
                            parent_names.add(index_to_name[parent_idx])
                    if parent_names:
                        dag[child_name] = parent_names

            # Add implicit dependencies from skip/stop rules
            # If question q0 has a rule that can affect q1 (stop, jump), then q1
            # must wait for q0 to complete so skip logic can evaluate properly.
            if (
                hasattr(survey, "rule_collection")
                and survey.rule_collection is not None
            ):
                non_default = getattr(survey.rule_collection, "non_default_rules", None)
                if non_default:
                    for rule in non_default:
                        source_idx = rule.current_q
                        if source_idx not in index_to_name:
                            continue
                        source_name = index_to_name[source_idx]
                        # All questions after the source depend on it
                        for target_idx in range(source_idx + 1, len(survey.questions)):
                            target_name = index_to_name[target_idx]
                            if target_name not in dag:
                                dag[target_name] = set()
                            dag[target_name].add(source_name)

            # A shared-state write is part of its interview's question sequence.
            # Later questions must not be rendered until preceding writes from that
            # same interview have committed. This adds no dependencies between
            # interviews, so respondents still run concurrently and observe
            # whichever complete log prefix exists when each question becomes ready.
            shared_steps = getattr(survey, "_state_writes", {})
            if shared_steps:
                preceding_writes = []
                for question in survey.questions:
                    question_name = question.question_name
                    if preceding_writes:
                        dag.setdefault(question_name, set()).update(preceding_writes)
                    anchored = shared_steps.get(question_name, [])
                    for step in anchored:
                        for ref in getattr(step, "answer_refs", []):
                            if ref.question_name != question_name:
                                dag.setdefault(question_name, set()).add(
                                    ref.question_name
                                )
                    if anchored:
                        preceding_writes.append(question_name)

            # Before-question operations and read scopes can reference earlier
            # answers too, without a template mentioning those answers.
            for mapping in (
                getattr(survey, "_state_before_writes", {}),
                getattr(survey, "_state_reads", {}),
            ):
                for question_name, steps in mapping.items():
                    for step in steps:
                        dag.setdefault(question_name, set()).update(
                            ref.question_name
                            for ref in step.answer_refs
                            if ref.question_name != question_name
                        )

            # Explicit reads divide an interview into snapshot phases. Every
            # question in a phase waits for its read anchor, and the next read
            # waits for the preceding phase to finish. This makes snapshot
            # identity follow Survey order rather than renderer timing.
            read_steps = getattr(survey, "_state_reads", {})
            read_indices = [
                index
                for index, question in enumerate(survey.questions)
                if read_steps.get(question.question_name)
            ]
            for position, anchor_index in enumerate(read_indices):
                anchor_name = index_to_name[anchor_index]
                next_index = (
                    read_indices[position + 1]
                    if position + 1 < len(read_indices)
                    else len(survey.questions)
                )
                for target_index in range(anchor_index + 1, next_index):
                    dag.setdefault(index_to_name[target_index], set()).add(anchor_name)
                if next_index < len(survey.questions):
                    next_name = index_to_name[next_index]
                    dag.setdefault(next_name, set()).update(
                        index_to_name[index]
                        for index in range(anchor_index, next_index)
                    )

            return dag

        # Fallback: no dependencies
        return {}

    def _extract_questions(self, survey: Any) -> list:
        """Extract questions from an EDSL Survey."""
        if hasattr(survey, "questions"):
            return list(survey.questions)
        if hasattr(survey, "_questions"):
            return list(survey._questions)
        return []

    def _get_question_name(self, question: Any) -> str:
        """Get the name/identifier of a question."""
        if hasattr(question, "question_name"):
            return question.question_name
        if hasattr(question, "name"):
            return question.name
        if isinstance(question, dict):
            return question.get(
                "question_name", question.get("name", str(id(question)))
            )
        return str(id(question))

    def _get_or_create_id(self, obj: Any) -> str:
        """Get or create an ID for an object."""
        if hasattr(obj, "id"):
            return str(obj.id)
        if hasattr(obj, "_id"):
            return str(obj._id)
        if isinstance(obj, dict) and "id" in obj:
            return str(obj["id"])
        return generate_id()

    @staticmethod
    def _resolve_question_options(
        options: Any, answer_dict: dict, scenario: Any, *, require_base: bool = False
    ) -> Any:
        """Resolve template variables in question_options.

        Handles:
        - String templates: "{{ q1.answer }}"
        - Lists containing templates: ["Fixed", "{{ q1.answer }}"]
        - Dict format: {"from": "{{ q1.answer }}", "add": ["Other"]}
        - Non-template values: returned as-is
        """

        # Dict format: {"from": "{{ q1.answer }}", "add": ["Option X"]}
        if isinstance(options, dict) and "from" in options:
            from_template = options["from"]
            additional = options.get("add", [])
            base = JobService._resolve_template_string(
                from_template, answer_dict, scenario
            )
            if isinstance(base, list):
                resolved = list(base)
                for option in additional:
                    if option not in resolved:
                        resolved.append(option)
                return resolved
            # A sample requires the full population, including its dynamic part.
            if require_base:
                return base
            return additional if additional else options

        # String template: "{{ q1.answer }}"
        if isinstance(options, str) and "{{" in options:
            return JobService._resolve_template_string(options, answer_dict, scenario)

        # Mixed static/dynamic list: render each templated option independently.
        if isinstance(options, list):
            return [
                (
                    JobService._resolve_template_string(option, answer_dict, scenario)
                    if isinstance(option, str) and "{{" in option
                    else option
                )
                for option in options
            ]

        # Non-template (None, scalar, etc.) — return as-is
        return options

    @staticmethod
    def _resolve_template_string(
        template: str, answer_dict: dict, scenario: Any
    ) -> Any:
        """Resolve a single template string like '{{ q1.answer }}' or '{{ scenario.var }}'."""
        from jinja2.exceptions import SecurityError
        from ..utilities.jinja import make_native_environment
        import re

        scenario_dict = dict(scenario) if scenario else {}
        answer_context = {
            question_name: {"answer": answer_value}
            for question_name, answer_value in answer_dict.items()
        }
        render_context = {
            **scenario_dict,
            **answer_context,
            "scenario": {
                k: v for k, v in scenario_dict.items() if not str(k).startswith("_")
            },
        }

        try:
            rendered = (
                make_native_environment().from_string(template).render(render_context)
            )
            if rendered != template:
                return rendered
        except SecurityError:
            raise
        except Exception:
            pass

        # Match {{ question_name.answer }}
        match = re.match(r"\{\{\s*(\w+)\.answer\s*\}\}", template.strip())
        if match:
            q_name = match.group(1)
            if q_name in answer_dict and answer_dict[q_name] is not None:
                return answer_dict[q_name]

        # Match {{ scenario.variable }}
        match = re.match(r"\{\{\s*scenario\.(\w+)\s*\}\}", template.strip())
        if match and scenario:
            attr = match.group(1)
            if hasattr(scenario, attr):
                return getattr(scenario, attr)
            if isinstance(scenario, dict) and attr in scenario:
                return scenario[attr]

        # Couldn't resolve — return the raw template
        return template

    def _to_dict(self, obj: Any) -> dict:
        """Convert an object to a dict for storage."""
        if hasattr(obj, "to_dict"):
            return obj.to_dict()
        if isinstance(obj, dict):
            return obj
        # Fallback: store the repr
        return {"_repr": repr(obj), "_type": type(obj).__name__}

    def _generate_question_permutations(
        self,
        questions: list,
        questions_to_randomize: list[str],
        options_to_pin: dict[str, list] | None = None,
    ) -> dict[str, list]:
        """
        Generate randomized question option permutations.

        For each question in questions_to_randomize that has question_options,
        generates a random permutation of those options.

        Args:
            questions: List of question objects from the survey
            questions_to_randomize: List of question names that should have
                                    their options randomized
            options_to_pin: Option values to retain at their original positions,
                            keyed by question name.

        Returns:
            Dict mapping question_name -> permuted options list
        """
        import random

        if not questions_to_randomize:
            return {}

        permutations = {}
        for question in questions:
            q_name = self._get_question_name(question)
            if q_name not in questions_to_randomize:
                continue

            # Get question options
            options = None
            if hasattr(question, "question_options"):
                options = question.question_options
            elif isinstance(question, dict) and "question_options" in question:
                options = question["question_options"]

            if options and isinstance(options, list) and len(options) > 1:
                # Generate a random permutation
                permutations[q_name] = self._shuffle_pinned(
                    options, (options_to_pin or {}).get(q_name, []), random
                )

        return permutations

    @staticmethod
    def _resolve_interview_options(
        question_data: dict,
        interview_def: InterviewDefinition | None,
        answer_dict: dict,
        scenario: Any,
        *,
        strict: bool = True,
    ) -> Any:
        """Resolve options and reproduce the interview's static or deferred draw.

        Results may include skipped/failed questions whose inputs never existed;
        strict=False preserves their unresolved metadata without attempting a draw.
        """
        name = question_data.get("question_name")
        permutations = (
            interview_def.question_option_permutations if interview_def else {}
        )
        draw = (
            interview_def.question_option_randomizations.get(name)
            if interview_def
            else None
        )
        options = JobService._resolve_question_options(
            permutations.get(name, question_data.get("question_options")),
            answer_dict,
            scenario,
            require_base=draw is not None and "sample_size" in draw,
        )
        if draw is None:
            return options
        if not isinstance(options, list):
            if strict:
                raise ValueError(
                    f"Randomized options for question {name!r} must resolve to a list; "
                    f"got {type(options).__name__}."
                )
            return None if "sample_size" in draw else options
        rng = random.Random(draw["seed"])
        if "sample_size" in draw:
            from ..questions.exceptions import QuestionValueError

            size = draw["sample_size"]
            if len(set(map(str, options))) != len(options):
                if strict:
                    raise QuestionValueError(
                        f"{name!r} needs a pool of unique choices."
                    )
                return None
            if size > len(options):
                if strict:
                    raise QuestionValueError(
                        f"{name!r} needs {size} choices but its pool contains {len(options)}."
                    )
                return None
            return rng.sample(options, size)
        return JobService._shuffle_pinned(options, draw["pin_options"], rng)

    @staticmethod
    def _resolve_question_items(
        question_data: dict,
        answer_dict: dict,
        scenario: Any,
        randomization_seed: int | None = None,
    ) -> Any:
        """Resolve matrix rows and reproduce their per-interview randomization."""
        items = JobService._resolve_question_options(
            question_data.get("question_items"), answer_dict, scenario
        )
        if not isinstance(items, list):
            return items
        if not question_data.get("randomize_items") or randomization_seed is None:
            return items
        return JobService._shuffle_pinned(
            items,
            question_data.get("items_to_pin") or [],
            random.Random(randomization_seed),
        )

    @staticmethod
    def _shuffle_pinned(items: list, pinned_values: list, rng) -> list:
        pinned = {i: value for i, value in enumerate(items) if value in pinned_values}
        movable = rng.sample(
            [value for value in items if value not in pinned_values],
            len(items) - len(pinned),
        )
        result = [None] * len(items)
        for index, value in pinned.items():
            result[index] = value
        movable_iter = iter(movable)
        return [next(movable_iter) if value is None else value for value in result]

    # =========================================================================
    # FileStore Blob Handling
    # =========================================================================

    def _is_filestore_dict(self, value: Any) -> bool:
        """Check if a dict represents a serialized FileStore."""
        if not isinstance(value, dict):
            return False
        # FileStore dicts have these characteristic keys
        return "base64_string" in value and "mime_type" in value and "suffix" in value

    def _offload_scenario_filestores(
        self, job_id: str, scenario_id: str, scenario_dict: dict
    ) -> dict:
        """
        Extract FileStore blobs from a scenario dict and store them separately.

        For each FileStore found in scenario values:
        1. Extract the base64_string
        2. Store it as a blob with a unique ID
        3. Replace base64_string with a blob reference

        Returns the modified scenario dict with blob references.
        """
        import base64

        modified = {}
        for key, value in scenario_dict.items():
            if self._is_filestore_dict(value):
                # This is a FileStore - offload its blob
                base64_str = value.get("base64_string")
                if base64_str and base64_str != "offloaded":
                    # Generate blob ID
                    blob_id = f"blob:{job_id}:{scenario_id}:{key}"

                    # Decode base64 to bytes and store
                    blob_data = base64.b64decode(base64_str)
                    metadata = {
                        "job_id": job_id,
                        "scenario_id": scenario_id,
                        "field_key": key,
                        "mime_type": value.get("mime_type"),
                        "suffix": value.get("suffix"),
                        "original_size": len(base64_str),
                    }
                    self._storage.write_blob(blob_id, blob_data, metadata)

                    # Replace base64_string with blob reference
                    modified_value = value.copy()
                    modified_value["base64_string"] = "offloaded"
                    modified_value["_blob_id"] = blob_id
                    modified[key] = modified_value
                else:
                    # Already offloaded or no base64_string
                    modified[key] = value
            else:
                modified[key] = value

        return modified

    def _restore_scenario_filestores(self, scenario_dict: dict) -> dict:
        """
        Restore FileStore blobs from storage into a scenario dict.

        For each offloaded FileStore (has _blob_id):
        1. Read the blob from storage
        2. Re-encode as base64
        3. Replace the base64_string

        Returns the restored scenario dict.
        """
        import base64

        modified = {}
        for key, value in scenario_dict.items():
            if (
                self._is_filestore_dict(value)
                and value.get("base64_string") == "offloaded"
            ):
                blob_id = value.get("_blob_id")
                if blob_id:
                    blob_data = self._storage.read_blob(blob_id)
                    if blob_data:
                        # Restore base64_string
                        modified_value = value.copy()
                        modified_value["base64_string"] = base64.b64encode(
                            blob_data
                        ).decode("utf-8")
                        # Remove blob reference (it's now inline)
                        modified_value.pop("_blob_id", None)
                        modified[key] = modified_value
                    else:
                        # Blob not found - keep as is
                        modified[key] = value
                else:
                    modified[key] = value
            else:
                modified[key] = value

        return modified

    def get_scenario_with_files(self, job_id: str, scenario_id: str) -> dict | None:
        """
        Get a scenario with FileStore blobs restored.

        Use this when you need the full scenario data including file content,
        such as when rendering prompts for LLM calls.
        """
        scenario_data = self._jobs.get_scenario(job_id, scenario_id)
        if scenario_data is None:
            return None
        return self._restore_scenario_filestores(scenario_data)

    # =========================================================================
    # Job Recovery (for Distributed Execution)
    # =========================================================================

    def recover_job(
        self, job_id: str, running_timeout: int = 300
    ) -> JobDefinition | None:
        """
        Recover a job's state from persistent storage.

        This is used after a process restart to rebuild volatile state
        (counters, ready queues) from persistent data (definitions, answers).

        Tasks that were RUNNING when the process died are reset to READY
        and requeued if they've been running longer than running_timeout.

        Args:
            job_id: ID of job to recover
            running_timeout: Seconds after which a RUNNING task is considered stale

        Returns:
            JobDefinition if job exists, None otherwise
        """
        job_def = self._jobs.get_definition(job_id)
        if not job_def:
            return None

        # Recover each interview
        for interview_id in job_def.interview_ids:
            self._recover_interview(job_id, interview_id, running_timeout)

        return job_def

    def _recover_interview(
        self, job_id: str, interview_id: str, running_timeout: int = 300
    ) -> None:
        """
        Rebuild interview state from persistent data.

        Reconstructs volatile counters from task statuses and answers.
        Requeues tasks that were RUNNING when process died.
        """
        interview_def = self._interviews.get_definition(job_id, interview_id)
        if not interview_def:
            return

        completed = 0
        skipped = 0
        failed = 0
        blocked = 0
        tasks_to_requeue = []

        for task_id in interview_def.task_ids:
            status = self._tasks.get_status(task_id)

            if status == TaskStatus.COMPLETED:
                completed += 1
            elif status == TaskStatus.SKIPPED:
                skipped += 1
            elif status == TaskStatus.FAILED:
                failed += 1
            elif status == TaskStatus.BLOCKED:
                blocked += 1
            elif status == TaskStatus.RUNNING:
                # Task was in-flight when process died
                # Check if it's been running too long
                # Since we don't track start time precisely, we assume stale
                tasks_to_requeue.append(task_id)
            elif status == TaskStatus.QUEUED or status == TaskStatus.RENDERING:
                # Was in process of being rendered/queued - requeue
                tasks_to_requeue.append(task_id)

        # Update volatile counters
        status = InterviewStatus(
            interview_id=interview_id,
            completed=completed,
            skipped=skipped,
            failed=failed,
            blocked=blocked,
        )
        self._storage.write_volatile(status.completed_key, completed)
        self._storage.write_volatile(status.skipped_key, skipped)
        self._storage.write_volatile(status.failed_key, failed)
        self._storage.write_volatile(status.blocked_key, blocked)

        # Requeue stale tasks
        for task_id in tasks_to_requeue:
            self._requeue_task(job_id, interview_id, task_id)

    def _requeue_task(self, job_id: str, interview_id: str, task_id: str) -> None:
        """
        Requeue a task that was in-flight when process died.

        Resets task to READY status and adds to ready queue.
        """
        # Check if task definition exists
        task_def = self._tasks.get_definition(job_id, interview_id, task_id)
        if not task_def:
            return

        # Check if all dependencies are satisfied
        # (they should be if task was previously RUNNING/QUEUED)
        deps_satisfied = True
        for dep_task_id in task_def.depends_on:
            dep_status = self._tasks.get_status(dep_task_id)
            if dep_status not in (TaskStatus.COMPLETED, TaskStatus.SKIPPED):
                deps_satisfied = False
                break

        if deps_satisfied:
            # Reset to READY and add to ready queue
            self._tasks.set_status(task_id, TaskStatus.READY)
            self._tasks.add_to_ready(job_id, task_id)
        else:
            # Dependencies not satisfied - set to PENDING
            self._tasks.set_status(task_id, TaskStatus.PENDING)

    def list_jobs(self, state: JobState | None = None) -> list[str]:
        """
        List all job IDs, optionally filtered by state.

        Args:
            state: If provided, only return jobs in this state

        Returns:
            List of job IDs
        """
        # Scan for job metadata keys
        keys = self._storage.scan_keys_persistent("job:*:meta")

        job_ids = []
        for key in keys:
            # Extract job_id from key pattern "job:{job_id}:meta"
            parts = key.split(":")
            if len(parts) >= 2:
                job_id = parts[1]
                if state is None:
                    job_ids.append(job_id)
                else:
                    job_state = self._jobs.get_state(job_id)
                    if job_state == state:
                        job_ids.append(job_id)

        return job_ids

    def get_incomplete_jobs(self) -> list[str]:
        """Get all jobs that are not yet completed."""
        incomplete = []
        for job_id in self.list_jobs():
            state = self._jobs.get_state(job_id)
            if state in (JobState.PENDING, JobState.RUNNING):
                incomplete.append(job_id)
        return incomplete

    def recover_all_incomplete_jobs(self, running_timeout: int = 300) -> list[str]:
        """
        Recover all incomplete jobs.

        Returns list of job IDs that were recovered.
        """
        incomplete = self.get_incomplete_jobs()
        recovered = []

        for job_id in incomplete:
            job_def = self.recover_job(job_id, running_timeout)
            if job_def:
                recovered.append(job_id)

        return recovered
