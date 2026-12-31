"""Compile human arrival acknowledgements into ordinary workflow steps."""

from edsl import QuestionMultipleChoice

from .definition import HumanStep
from .experiment import WorkflowExperiment

DEFAULT_TEXT = (
    "Select Ready when you are prepared to begin. "
    "The experiment will wait for every human participant."
)


def add_readiness(experiment, *, name="ready", text=DEFAULT_TEXT):
    """Gate every original root on all human seats, without new runtime types.

    Execution bindings are disjoint for the saved roster. Reusing the occupied
    human selectors therefore assigns each human exactly one acknowledgement
    and assigns none to automatic seats. All-assigned completion forms the
    barrier. Descendants retain their original dependencies and time anchors.
    """
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Readiness name must be nonempty")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Readiness text must be nonempty")
    experiment.validate()
    bindings = [
        binding
        for binding in experiment.execution_plan.bindings
        if binding.executor.kind == "human"
        and any(binding.selector.matches(a.traits) for a in experiment.agents)
    ]
    if not bindings:
        raise ValueError("Readiness requires at least one human participant")
    names = (
        [name]
        if len(bindings) == 1
        else [f"{name}-{index + 1}" for index in range(len(bindings))]
    )
    collisions = set(names) & {s.name for s in experiment.workflow.steps}
    if collisions:
        raise ValueError(f"Readiness step names already exist: {sorted(collisions)}")
    survey = QuestionMultipleChoice(
        question_name="ready", question_text=text, question_options=["Ready"]
    ).to_survey()
    gates, assignments = [], []
    for step_name, binding in zip(names, bindings):
        gates.append(
            HumanStep(
                step_name,
                survey,
                assignee=binding.selector,
                output_visibility=(),
                metadata={"title": "Ready to begin"},
            ).to_dict()
        )
        assignments.append(
            {
                "step": step_name,
                "participants": [
                    a.name
                    for a in experiment.agents
                    if binding.selector.matches(a.traits)
                ],
            }
        )
    data = experiment.to_dict()
    roots = []
    for step in data["workflow"]["steps"]:
        if not step["after"] and not step["settled_after"]:
            step["after"] = list(names)
            roots.append(step["name"])
    if not roots:
        raise ValueError("Readiness requires a workflow with an initial step")
    data["workflow"]["steps"] = gates + data["workflow"]["steps"]
    updated = WorkflowExperiment.from_dict(data, runtime=experiment.runtime)
    return updated, {
        "ready_steps": assignments,
        "gated_roots": roots,
        "human_count": sum(len(row["participants"]) for row in assignments),
        "step_count": len(updated.workflow.steps),
        "policy": "all_humans",
        "model_calls": 0,
    }
