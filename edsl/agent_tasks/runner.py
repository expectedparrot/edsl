"""One workspace and one conversation per EDSL interview."""

import asyncio
from dataclasses import dataclass, field
import json
import re
from time import monotonic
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
class AgentRuntime:
    """Trusted, run-only configuration. A sandbox factory takes the assigned model."""

    sandbox: Callable[..., AsyncContextManager[Workspace]]
    harness: Harness = field(default_factory=Pi)
    max_tool_calls: int = 20
    timeout: float = 300
    checks: dict[str, Callable[[FileTree], None]] = field(default_factory=dict)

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
            self.tools += 1
            if self.tools > self.limit:
                raise RuntimeError("Interview tool limit reached")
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
                elapsed=round(monotonic() - self.start, 4),
                **fields,
            )
        )

    def data(self):
        calls = [c for e in self.events for c in e.get("calls", ())]
        return dict(
            status=self.events[-1]["event"],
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
            initial_files=list(files) if tools else [],
        )
    )
    log.record("question", sandbox_access=tools, text=q.question_text)
    for attempt in range(2):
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


async def _one(interview, model, files, runtime, parameters):
    survey = interview.survey
    log = _Recording(runtime, model, interview.index, files)
    answers = {}
    attributes = survey.question_to_attributes()

    async def conduct():
        async with runtime.sandbox(model) as workspace:
            await workspace.put(files)
            async with runtime.harness.connect(
                workspace, model, runtime.max_tool_calls, log.record
            ) as session:
                context = interview.route_context()
                current = survey.next_question(answers=context)
                while current != EndOfSurvey:
                    name = log.question = current.question_name
                    if name in answers:
                        raise ValueError(f"Repeated question on route: {name}")
                    q = interview.render(current, answers)
                    attributes[name].update(
                        question_text=q.question_text,
                        question_options=getattr(q, "question_options", None),
                    )
                    answers[name] = await _turn(
                        interview,
                        q,
                        session,
                        workspace,
                        files,
                        log,
                        runtime,
                        not parameters.skip_retry,
                    )
                    context[f"{name}.answer"] = answers[name]
                    current = survey.next_question(current, context)

    try:
        await asyncio.wait_for(conduct(), timeout=runtime.timeout)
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
        log.record("finished")
    return Result(
        agent=interview.agent,
        scenario=interview.scenario,
        model=model,
        iteration=interview.iteration,
        survey=survey,
        indices=interview.indices,
        question_to_attributes=attributes,
        answer={name: answers.get(name) for name in survey.question_names},
        validated_dict={name: name in answers for name in survey.question_names},
        raw_model_response=log.costs,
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
    seeds = {q.files for q in tasks.values() if q.files}
    if len(seeds) > 1:
        raise ValueError("All tasks share one initial FileTree per interview")
    seed = next(iter(seeds), None)
    if seed and any(
        not isinstance(s.get(seed), FileTree) for s in job.scenarios or [{}]
    ):
        raise ValueError(f"Expected a scenario FileTree in {seed!r}")
    limit = params.max_concurrency if params.max_concurrency is not None else 4
    if any(type(n) is not int or n < 1 for n in (limit, params.n)):
        raise ValueError("Expected positive integer n and max_concurrency")
    if params.interview_schedule != "concurrent":
        limit = 1

    count = len(job) * params.n
    assignments = enumerate(
        (i, iteration)
        for iteration in range(params.n)
        for i in job.generate_interviews()
    )
    rows = {}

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
            files = item.scenario[seed] if seed else FileTree({})
            rows[index] = await _one(interview, item.model, files, runtime, params)

    workers = [asyncio.create_task(worker()) for _ in range(min(limit, count))]
    try:
        await asyncio.gather(*workers)
    finally:
        for task in workers:
            task.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
    return Results(survey=survey, data=[rows[i] for i in range(len(rows))])
