"""One persistent workspace and conversation per role in an EDSL interview."""

import asyncio
from contextlib import AsyncExitStack
from copy import deepcopy
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
import json
import re
from time import monotonic
from uuid import uuid4
from typing import AsyncContextManager, Callable, Protocol

from edsl.file_trees import FileTree
from edsl.interviews.direct import DirectInterview, decode_answer, question_contract
from edsl.questions.exceptions import QuestionErrors
from edsl.results import Result, Results
from edsl.surveys.base import EndOfSurvey

from .pi import Pi


class Workspace(Protocol):
    async def put(self, files: FileTree) -> None: ...
    async def get(self, paths: list[str]) -> FileTree: ...


class Session(Protocol):
    async def ask(self, prompt: str, *, tools: bool) -> str: ...


class Harness(Protocol):
    def connect(
        self, workspace, model, limit, record
    ) -> AsyncContextManager[Session]: ...


@dataclass(frozen=True)
class _Fork:
    after: str
    branches: dict


@dataclass(frozen=True)
class AgentRuntime:
    """Trusted, run-only configuration. A sandbox factory takes the assigned model."""

    sandbox: Callable[..., AsyncContextManager[Workspace]]
    harness: Harness = field(default_factory=Pi)
    max_tool_calls: int = 20
    timeout: float = 300
    checks: dict[str, Callable[[FileTree], None]] = field(default_factory=dict)

    _fork: _Fork | None = field(default=None, repr=False)

    def fork(self, *, after: str, branches: Mapping[str, Mapping]):
        """Run a shared prefix once, then continue with each scenario patch.

        Branch names are recorded as scenario.branch, outside the prompts.
        Each branch inherits the prefix's answers, conversation and workspace.
        """
        if self._fork is not None:
            raise ValueError("Only one fork point per run is supported")
        if not isinstance(after, str) or not after:
            raise ValueError("Specify a question name for the fork")
        if not isinstance(branches, Mapping) or len(branches) < 2:
            raise ValueError("Provide at least two named branches")
        patches = {}
        for label, values in branches.items():
            if (
                not isinstance(label, str)
                or not label.strip()
                or not isinstance(values, Mapping)
            ):
                raise ValueError(
                    "Each branch needs a name and a mapping of scenario fields"
                )
            if any(
                not isinstance(k, str)
                or not k.isidentifier()
                or k.startswith("_")
                or k in ("branch", "fork_parent")
                for k in values
            ):
                raise ValueError(
                    "Use public scenario fields other than branch and fork_parent"
                )
            patches[label] = deepcopy(dict(values))
        return replace(self, _fork=_Fork(after, patches))

    def __post_init__(self):
        if (
            type(self.max_tool_calls) is not int
            or self.max_tool_calls < 1
            or not self.timeout > 0
        ):
            raise ValueError("Expected positive timeout and tool call limit")


def _answer(text, name):
    """Accept one final JSON object, optionally fenced or preceded by prose."""
    text = text.strip()
    match = re.fullmatch(
        r"(?:[^{}`]*\n)?(?P<fence>```(?:json)?\s*)?(?P<object>\{.*\})(?(fence)\s*```)",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if not match:
        raise ValueError(
            f"Return only a JSON object with key {name!r} and your answer as its value."
        )
    answer = json.loads(match["object"])
    if set(answer) != {name}:
        raise ValueError(f"Return exactly one JSON key, {name!r}")
    return answer


class _Recording:
    def __init__(self, runtime, model, index, files):
        self.start = monotonic()
        self.events = []
        self.snapshots = {}
        self.costs = {}
        self.question = None
        self.fork = None
        self.role = "main"
        self.tools = 0
        self.limit = runtime.max_tool_calls
        self.record(
            "start",
            index=index,
            harness=type(runtime.harness).__name__,
            sandbox=type(runtime.sandbox).__name__,
            model=model.model,
            provider=model._inference_service_,
            inputs={
                p: files[p]
                for p in getattr(runtime.harness, "trace_files", ())
                if p in files and isinstance(files[p], str) and len(files[p]) <= 8192
            },
        )

    def record(self, event, **fields):
        if event == "tool":
            if self.tools >= self.limit:
                raise RuntimeError("Interview tool limit reached")
            self.tools += 1
        if event == "model_calls":
            key = f"{self.question}_cost"
            for call in fields["calls"]:
                cost = call.get("cost")
                if cost is not None:
                    self.costs[key] = self.costs.get(key, 0.0) + cost
        self.events.append(
            dict(
                event=event,
                question=self.question,
                role=self.role,
                elapsed=round(monotonic() - self.start, 4),
                **fields,
            )
        )

    def data(self):
        calls = [c for e in self.events for c in e.get("calls", ())]
        return dict(
            status=self.events[-1]["event"],
            **({"fork": self.fork} if self.fork else {}),
            events=self.events,
            files=self.snapshots,
            model_calls=len(calls),
            tool_calls=self.tools,
            estimated_model_cost_usd=(
                sum(self.costs.values())
                if calls and all(c.get("cost") is not None for c in calls)
                else None
            ),
        )


async def _turn(interview, q, session, workspace, files, log, runtime, retry):
    name = q.question_name
    tools = q.question_type == "agent_task"
    prompt = json.dumps(
        dict(
            question=question_contract(interview, q),
            response_format=f'End with only {{"{name}": <raw answer>}}. No explanation or markdown.',
            sandbox_access=tools,
            required_files=q.outputs if tools else [],
            **({"role": log.role} if log.role != "main" else {}),
            **({"received_files": list(q.inputs)} if tools and q.inputs else {}),
            initial_files=list(files) if tools else [],
        )
    )
    log.record(
        "question",
        sandbox_access=tools,
        text=q.question_text,
        **({"inputs": q.inputs} if tools and q.inputs else {}),
    )
    for attempt in range(2):
        # Roles run serially, but another role may have spent this session's
        # allowance since its previous turn. Enforce it before tool execution.
        if hasattr(session, "set_tool_budget"):
            session.set_tool_budget(log.limit - log.tools)
        text = await session.ask(prompt, tools=tools)
        try:
            raw = _answer(text, name)[name]
            if tools and (not isinstance(raw, str) or not raw.strip()):
                raise ValueError("Return a nonempty text summary")
            answer = decode_answer(interview, q, raw)
            if tools:
                snapshot = await workspace.get(q.outputs)
                if name in runtime.checks:
                    runtime.checks[name](snapshot)
                log.snapshots[name] = snapshot.to_dict()
        except (QuestionErrors, ValueError, FileNotFoundError) as exc:
            log.record("rejected", attempt=attempt + 1, reason=str(exc), response=text)
            if attempt or not retry:
                raise
            prompt = f"Correct the previous response for {name}. {exc}"
            log.record("correction", text=prompt)
        else:
            log.record("answered")
            return answer


def _plan(survey, scenarios):
    """Check references in survey order and find each role's initial project."""
    seeds, outputs = {}, {}
    for task in survey.questions:
        if task.question_type != "agent_task":
            continue
        role = task.role
        if task.files:
            if seeds.setdefault(role, task.files) != task.files:
                raise ValueError(
                    f"All tasks for role {role!r} share one initial FileTree"
                )
            for scenario in scenarios or [{}]:
                if not isinstance(scenario.get(task.files), FileTree):
                    raise ValueError(f"Expected a scenario FileTree in {task.files!r}")
        for source, path in task.inputs.values():
            if path not in outputs.get(source, ()):
                raise ValueError(
                    f"{task.question_name!r} requires an earlier declared output: {source!r} / {path!r}"
                )
        outputs[task.question_name] = task.outputs
    return seeds


def _deliveries(task, log):
    """Use the accepted snapshot even if the author changed the live file."""
    files = {}
    for dest, (name, path) in task.inputs.items():
        if name not in log.snapshots:
            raise ValueError(
                f"{task.question_name!r} requires an output from skipped task {name!r}"
            )
        files[dest] = FileTree.from_dict(log.snapshots[name])[path]
    return FileTree(files)


def _seed_with_inputs(seed, incoming):
    if not incoming:
        return seed
    if seed.keys() & incoming.keys():
        raise ValueError("An incoming file would overwrite an initial file")
    return FileTree(
        {**seed, **incoming}, directories=seed.directories, executables=seed.executables
    )


@dataclass
class _Checkpoint:
    """Transient controller state. Never attach a checkpoint to a Result."""

    log: _Recording
    answers: dict
    attributes: dict
    roles: dict
    checkpoint_id: str = field(default_factory=lambda: str(uuid4()))

    def continuation(self, label, plan, index):
        log = deepcopy(self.log)
        # Wall time spent waiting for a concurrency slot isn't interview time.
        log.start = monotonic() - log.events[-1]["elapsed"]
        # Each row includes the prefix for replay. Allocate its actual charges
        # equally so summing the Results counts each model call exactly once.
        log.fork = dict(
            parent=index,
            checkpoint_id=self.checkpoint_id,
            branch=label,
            after=plan.after,
            branches=len(plan.branches),
            shared_cost_usd=sum(log.costs.values()),
            shared_tool_calls=log.tools,
        )
        log.costs = {k: v / len(plan.branches) for k, v in log.costs.items()}
        log.record("fork", **log.fork)
        return log, deepcopy(self.answers), deepcopy(self.attributes)


async def _checkpoint(log, answers, attributes, sessions):
    roles = {}
    for role, (_, workspace, session, initial) in sessions.items():
        if not hasattr(workspace, "checkpoint") or not hasattr(session, "checkpoint"):
            raise TypeError(
                "Forking requires checkpoint() on the workspace and harness session"
            )
        roles[role] = await workspace.checkpoint(), await session.checkpoint(), initial
    log.record("checkpoint")
    return _Checkpoint(log, answers, attributes, roles)


def _result_fields(names, answers, log, treatment):
    """Distinguish an attempted question from a skip or an unreached turn."""
    presented = {e["question"] for e in log.events if e["event"] == "question"}
    raw = dict(log.costs)
    validated = {f"{name}_validated": True for name in answers}
    last = log.events[-1]
    reached = len(names) if last["event"] == "finished" else 0
    if last["event"] == "failed" and log.question is not None:
        reached = names.index(log.question)
        raw[f"{log.question}_response_metadata"] = {"failure": last["error"]}
    for name in names[:reached]:
        if name not in presented:
            raw[f"{name}_question_presented"] = False
            raw[f"{name}_response_metadata"] = {
                "task_status": "skipped",
                "provider_calls_attempted": 0,
            }
    for name in presented:
        raw[f"{name}_question_presented"] = True

    randomization = {}
    if treatment is not None:
        questions = list(treatment.get("exposure_questions", []))
        exposed = [name for name in questions if name in presented]
        randomization = {
            "treatment_assignment": deepcopy(treatment),
            "treatment_exposure": {
                "questions": questions,
                "exposed_questions": exposed,
                "exposed": bool(exposed) if questions else None,
            },
        }
    return dict(
        validated_dict=validated, raw_model_response=raw, randomization=randomization
    )


async def _one(
    interview, model, seeds, runtime, parameters, treatment, parent=None, label=None
):
    from edsl.scenarios import Scenario

    survey = interview.survey
    plan = runtime._fork
    if parent is None:
        log = _Recording(runtime, model, interview.index, seeds.get("main", FileTree()))
        answers = {}
        attributes = survey.question_to_attributes()
    else:
        log, answers, attributes = parent.continuation(label, plan, interview.index)
        interview = replace(
            interview, scenario=interview.scenario + Scenario(plan.branches[label])
        )

    async def conduct():
        from edsl.agents import Agent

        # Keep earlier roles alive until the interview ends, including across
        # conditional routes. Skipped roles consume no sandbox or model calls.
        async with AsyncExitStack() as stack:
            sessions = {}
            context = interview.route_context()
            context.update({f"{k}.answer": v for k, v in answers.items()})
            current = survey.next_question(
                plan.after if parent else None, answers=context
            )
            while current != EndOfSurvey:
                name = log.question = current.question_name
                if name in answers:
                    raise ValueError(f"Repeated question on route: {name}")
                task = current.question_type == "agent_task"
                if task:
                    log.role = current.role
                role = log.role
                incoming = _deliveries(current, log) if task else FileTree()
                if role not in sessions:
                    actor = (
                        interview
                        if role == "main"
                        else replace(interview, agent=Agent(name=role))
                    )
                    options = {}
                    limit = log.limit - log.tools
                    if parent and role in parent.roles:
                        snapshot, state, files = parent.roles[role]
                        seed = _seed_with_inputs(deepcopy(snapshot), incoming)
                        options["resume"] = deepcopy(state)
                    else:
                        files = seed = _seed_with_inputs(
                            seeds.get(role, FileTree()), incoming
                        )
                    workspace = await stack.enter_async_context(runtime.sandbox(model))
                    await workspace.put(seed)
                    session = await stack.enter_async_context(
                        runtime.harness.connect(
                            workspace, model, limit, log.record, **options
                        )
                    )
                    sessions[role] = actor, workspace, session, files
                else:
                    actor, workspace, session, files = sessions[role]
                    if incoming:
                        if not hasattr(workspace, "deliver"):
                            raise TypeError(
                                "This sandbox must implement deliver(files) to receive files after startup"
                            )
                        await workspace.deliver(incoming)
                q = actor.render(current, answers)
                attributes[name].update(
                    question_text=q.question_text,
                    question_options=getattr(q, "question_options", None),
                )
                answers[name] = await _turn(
                    actor,
                    q,
                    session,
                    workspace,
                    files,
                    log,
                    runtime,
                    not parameters.skip_retry,
                )
                if plan and parent is None and name == plan.after:
                    return await _checkpoint(log, answers, attributes, sessions)
                context[f"{name}.answer"] = answers[name]
                current = survey.next_question(current, context)

    try:
        checkpoint = await asyncio.wait_for(conduct(), timeout=runtime.timeout)
    except Exception as exc:
        log.record("failed", error=type(exc).__name__)
        if parameters.stop_on_exception or parameters.raise_validation_errors:
            raise
        if parameters.print_exceptions:
            import warnings

            warnings.warn(
                f"Agent interview {interview.index} failed at {log.question!r} ({type(exc).__name__})",
                RuntimeWarning,
            )
    else:
        if checkpoint is not None:
            return checkpoint
        log.record("finished")
    scenario = interview.scenario
    if plan:
        scenario = scenario + Scenario(
            {"branch": label, "fork_parent": interview.index}
        )
    return Result(
        agent=interview.agent,
        scenario=scenario,
        model=model,
        iteration=interview.iteration,
        survey=survey,
        indices=interview.indices,
        question_to_attributes=attributes,
        answer={name: answers.get(name) for name in survey.question_names},
        **_result_fields(survey.question_names, answers, log, treatment),
        metadata={"agent_session": log.data()},
    )


async def run_agents(job, config):
    """Bound provisioning and keep rows in assignment order, even on partial failure."""
    runtime = config.environment.agent_runtime
    params = config.parameters
    if not isinstance(runtime, AgentRuntime):
        raise TypeError("Pass agent_runtime=AgentRuntime(...)")
    if not job.models:
        raise ValueError("Choose the agent model explicitly with .by(Model(...))")
    if (
        params.background
        or params.use_api_proxy
        or params.use_remote_inference_endpoint
        or (
            params.offload_execution
            and "offload_execution" in getattr(params, "_explicit_parameters", ())
        )
    ):
        raise ValueError(
            "Agent interviews use local orchestration without EDSL offload or proxy"
        )
    if job._depends_on is not None or params.interview_schedule not in (
        "concurrent",
        "serial",
        "sequential",
    ):
        raise ValueError("Agent interviews require independent assignments")
    survey = job.survey
    if any(getattr(q, "_model", None) is not None for q in survey.questions):
        raise ValueError(
            "Agent interviews use one model. Remove per-question model overrides."
        )
    if any(
        q.question_type
        in {
            "compute",
            "functional",
            "interview",
            "group_discussion",
            "image_generation",
        }
        for q in survey.questions
    ):
        raise ValueError(
            "Agent interviews support tasks and direct-response questions only"
        )
    if survey.scale_direction_randomization:
        raise ValueError("Agent interviews require fixed scale directions")
    if (
        survey.question_sampling
        or survey.question_order.get("block_order")
        or any(b["method"] == "permute" for b in survey.question_order["blocks"])
        or any(getattr(q, "option_sample_size", None) for q in survey.questions)
    ):
        raise ValueError("Agent interviews require fixed question order and selection")
    tasks = {
        q.question_name: q for q in survey.questions if q.question_type == "agent_task"
    }
    if runtime.checks.keys() - tasks.keys():
        raise ValueError("Output checks must refer to agent tasks")
    seeds = _plan(survey, job.scenarios)
    plan = runtime._fork
    if plan:
        if plan.after not in survey.question_names[:-1]:
            raise ValueError("Fork after an existing question with a follow-up")
        for scenario in job.scenarios or [{}]:
            if {"branch", "fork_parent"}.intersection(scenario):
                raise ValueError(
                    "Forking reserves scenario.branch and scenario.fork_parent"
                )
        if any(
            set(patch).intersection(seeds.values()) for patch in plan.branches.values()
        ):
            raise ValueError("Forks cannot replace a role's initial FileTree")
    limit = params.max_concurrency if params.max_concurrency is not None else 4
    if any(type(n) is not int or n < 1 for n in (limit, params.n)):
        raise ValueError("Expected positive integer n and max_concurrency")
    if params.interview_schedule != "concurrent":
        limit = 1

    if job.treatment_assignment is not None:
        from edsl.jobs.async_interview_runner import AsyncInterviewRunner

        # Apply the ordinary runner's schedule validation and scenario selection
        # before any sandbox starts, including for repeated assignments.
        job.replace_missing_objects()
        count = len(job.agents) * len(job.models) * params.n
        scheduled = AsyncInterviewRunner(job, config)._expand_interviews()
        assignments = enumerate((i, i.iteration) for i in scheduled)
    else:
        count = len(job) * params.n
        assignments = enumerate(
            (i, iteration)
            for iteration in range(params.n)
            for i in job.generate_interviews()
        )
    rows = {}
    slots = asyncio.Semaphore(limit)

    async def execute(*args):
        async with slots:
            return await _one(*args)

    async def worker():
        for index, (item, iteration) in assignments:
            interview = DirectInterview(
                item.survey,
                item.agent,
                item.scenario,
                index,
                count,
                item.indices,
                iteration,
                True,
            )
            files = {role: item.scenario[key] for role, key in seeds.items()}
            args = (
                interview,
                item.model,
                files,
                runtime,
                params,
                getattr(item, "treatment_assignment", None),
            )
            prefix = await execute(*args)
            if isinstance(prefix, _Checkpoint):
                rows[index] = await _gather(
                    execute(*args, prefix, label) for label in plan.branches
                )
            else:
                # The route ended or failed before the fork. Keep the one
                # observed trajectory rather than fabricating branch results.
                rows[index] = [prefix]

    await _gather(worker() for _ in range(min(limit, count)))
    return Results(
        survey=survey, data=[row for i in range(len(rows)) for row in rows[i]]
    )


async def _gather(coroutines):
    """Cancel and close sibling sessions on fail-fast, including nested forks."""
    tasks = [asyncio.create_task(c) for c in coroutines]
    try:
        return await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
