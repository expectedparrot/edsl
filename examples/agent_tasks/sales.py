"""Two independent Pi interviews using one Modal sandbox per sales desk."""

from pathlib import Path

from edsl import (
    Agent,
    AgentList,
    FileTree,
    Model,
    QuestionAgentTask,
    QuestionMultipleChoice,
    Scenario,
    ScenarioList,
    Survey,
)
from edsl.agent_tasks import AgentRuntime, ModalSandbox, Pi


def sales_job(model):
    survey = Survey(
        [
            QuestionAgentTask(
                question_name="draft",
                question_text="Read sales.csv for {{ agent.desk }}. Write the total sales in report.md. Answer with a one-line summary.",
                files="project",
                outputs=["report.md"],
            ),
            QuestionMultipleChoice(
                question_name="review",
                question_text="The editor also requires the mean. Does your report need revision?",
                question_options=["Yes", "No"],
            ),
            QuestionAgentTask(
                question_name="revise",
                question_text="Append the mean to the existing report.md, retaining its total. Summarize the change.",
                outputs=["report.md"],
            ),
        ]
    )
    survey.add_skip_rule("revise", "{{ review.answer }} == 'No'")
    agents = AgentList(
        [Agent(name=name, traits={"desk": name}) for name in ("north", "south")]
    )
    scenarios = ScenarioList(
        [
            Scenario({"project": FileTree({"sales.csv": "sales\n" + sales})})
            for sales in ("12\n18\n30\n", "9\n21\n51\n")
        ]
    )
    return survey.by(agents).by(scenarios).by(model).zip_assign()


def main(output):
    output.mkdir(mode=0o700, parents=True)
    job = sales_job(Model("claude-haiku-4-5", service_name="anthropic"))
    results = job.run(
        agent_runtime=AgentRuntime(
            sandbox=ModalSandbox(model_secret="anthropic-api-key"),
            harness=Pi(trace_files=("sales.csv", "report.md")),
            max_tool_calls=12,
        ),
        max_concurrency=2,
    )
    results.git.save(output / "interviews.ep", sync_coop=False)
    results.export_agent_replay(output / "replay.html")
    for row in results:
        print(row.agent.name, row.agent_session["status"], row.answer)
    print(f"Estimated model cost: ${results.compute_job_cost():.4f}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "output", type=Path, help="New directory for Results and replay"
    )
    main(parser.parse_args().output)
