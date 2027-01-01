"""Resolve local direct-response interviews, without invoking a model."""

import json
from hashlib import sha256
from itertools import islice

from edsl.interviews.direct import DirectInterview

from edsl.cli_shared import load_any_object


def _component(path, expected):
    obj = load_any_object(path, preview=True)
    if not isinstance(obj, expected) or not len(obj):
        raise ValueError(f"Expected a nonempty {expected.__name__} in {path}.")
    return obj


def interview_schedule(path, agents, scenarios, index):
    """Return the ordered selection, its size, and an identity for draft resumption."""
    from edsl import Agent, AgentList, Jobs, Model, Scenario, ScenarioList, Survey
    from .job_prompt_preview import expand_assignment_schedule

    source = load_any_object(path, preview=True)
    contextual = bool(agents or scenarios or isinstance(source, Jobs))
    if isinstance(source, Survey):
        if not contextual:
            if index:
                raise ValueError("This survey has only interview 0.")
            only = DirectInterview(
                source, Agent(instruction=""), Scenario(), 0, 1, {}, 0, False
            )
            return iter([only]), 1, only.digest()
        job = Jobs(survey=source)
        if agents:
            job = job.by(_component(agents, AgentList))
        if scenarios:
            job = job.by(_component(scenarios, ScenarioList))
    elif isinstance(source, Jobs):
        if agents or scenarios:
            raise ValueError(
                "A Jobs input already defines the assignment. Use ep jobs edit to change its lists."
            )
        job = source
    else:
        raise ValueError(
            "Pass a local Survey or Jobs file. Supply lists with --agents and --scenarios."
        )

    if not job.models:
        job.models = [Model("test")]
    if (
        job.survey.questions_to_randomize
        or job.survey.scale_direction_randomization
        or job.survey.question_sampling
    ):
        raise ValueError("Use fixed questions and options for direct responses.")
    _, interviews, count = expand_assignment_schedule(job)
    if not count:
        raise ValueError("The assignment schedule contains no interviews.")
    ordered = (
        DirectInterview(
            item.survey,
            item.agent,
            item.scenario,
            i,
            count,
            item.indices,
            item.iteration,
            True,
        )
        for i, item in enumerate(interviews)
    )
    if index is not None or count == 1:
        index = index or 0
        selected = next(islice(ordered, index, index + 1), None)
        if selected is None:
            raise ValueError(
                f"No interview at index {index}. This input has {count} interviews."
            )
        return iter([selected]), 1, selected.digest()

    # Bind even unanswered rows to the saved assignment, without expanding the product.
    payload = json.dumps(
        [count, job.to_dict(add_edsl_version=False)], sort_keys=True, default=str
    )
    return ordered, count, sha256(payload.encode()).hexdigest()
