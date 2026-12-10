"""Describe declared model context without running a participant or rendering a run."""

import click

from edsl.cli_shared import output, error, EXIT_USAGE


def context_inventory(experiment, step_name=None):
    """Keep within-survey memory distinct from own history and live state."""
    selected = [
        s for s in experiment.workflow.steps if step_name is None or s.name == step_name
    ]
    if not selected:
        raise ValueError(f"Unknown step: {step_name}")
    rows, review = [], []
    for step in selected:
        memory = step.survey.memory_plan.to_dict().get("data", {})
        earlier, questions = [], []
        for question in step.survey.questions:
            name = question.question_name
            recalled = list(memory.get(name, {}).get("prior_questions", []))
            questions.append(
                {
                    "name": name,
                    "type": question.question_type,
                    "earlier_questions": list(earlier),
                    "memory_questions": recalled,
                }
            )
            if earlier and not recalled:
                review.append(
                    {
                        "code": "NO_PRIOR_QUESTION_MEMORY",
                        "step": step.name,
                        "question": name,
                        "earlier_questions": list(earlier),
                        "message": "This later model call has no declared earlier-question memory. Check whether earlier instructions, information or answers are needed.",
                    }
                )
            earlier.append(name)
        rows.append(
            {
                "step": step.name,
                "questions": questions,
                "participant_history": [h.to_dict() for h in step.participant_history],
                "state_reads": [
                    {"state_id": r.state_id, "target": r.target} for r in step.reads
                ],
                "live_observation_targets": list(
                    step.metadata.get("live_observation", {}).get("targets", [])
                ),
            }
        )
    return {
        "name": experiment.workflow.name,
        "steps": rows,
        "review_items": review,
        "model_calls": 0,
        "note": "Static declarations, not rendered prompts. Review items are advisory: independent questions or explicit piping may need no memory. State reads alone do not put every field into a prompt. Verify actual saved prompts for the intended participant, state and history.",
    }


def register_context_command(group):
    @group.command("context")
    @click.option(
        "--file", "file_path", required=True, help="Workflow experiment JSON file."
    )
    @click.option(
        "--step", "step_name", help="Inspect one named step; omit for all steps."
    )
    def context(file_path, step_name):
        """Inspect question memory, participant history and live observations."""
        from .orchestration import _load_experiment

        experiment = _load_experiment(file_path)
        try:
            data = context_inventory(experiment, step_name)
        except ValueError as exc:
            error("USAGE_ERROR", str(exc), exit_code=EXIT_USAGE)
        output(data)
