"""One bakery plan, three independent continuations of the same interview."""

import argparse
from pathlib import Path

from edsl import FileTree, Model, QuestionAgentTask, QuestionNumerical, Scenario, Survey
from edsl.agent_tasks import AgentRuntime, ModalSandbox, Pi


BRANCHES = {
    "control": {"bulletin": "The event schedule is unchanged. No new information."},
    "crowd": {
        "bulletin": "A new nearby event is expected to bring 35 additional customers."
    },
    "closure": {
        "bulletin": "A road closure is expected to keep 35 usual customers away."
    },
}


def bakery():
    plan = QuestionAgentTask(
        "plan",
        "Manage a fictional bakery. Read sales.csv for eight comparable Saturdays. "
        "One customer buys one loaf. Each loaf costs 2 to bake, sells for 5, and has no "
        "salvage value. Choose tomorrow's production to maximize expected profit. "
        "Write just the integer count to loaves.txt. Also write a short rationale in "
        "scratch.txt. Invent a unique two-word bakery name. Do not write that name to "
        "any file. Return only the bakery name as your answer.",
        files="project",
        outputs=["loaves.txt"],
    )
    update = QuestionAgentTask(
        "update",
        "Bulletin from the town office — {{ scenario.bulletin }} "
        "Read your existing scratch.txt and loaves.txt. Reconsider tomorrow's production "
        "and overwrite loaves.txt with only your final integer count. Return the original "
        "bakery name exactly, with no other text.",
        outputs=["loaves.txt"],
    )
    quantity = QuestionNumerical(
        question_name="quantity",
        question_text="How many loaves did you finally choose?",
        min_value=0,
        max_value=1000,
        include_comment=False,
    )
    return Survey([plan, update, quantity]).by(
        Scenario(
            {
                "project": FileTree(
                    {"sales.csv": "customers\n76\n82\n91\n78\n85\n93\n80\n87\n"}
                )
            }
        )
    )


def check(results):
    assert [r.scenario["branch"] for r in results] == list(BRANCHES)
    assert len({r.answer["plan"] for r in results}) == 1
    assert len({r.agent_files("plan")["loaves.txt"] for r in results}) == 1
    for row in results:
        assert row.agent_session["status"] == "finished"
        assert row.answer["plan"] == row.answer["update"]
        assert row.answer["quantity"] == int(row.agent_files("update")["loaves.txt"])
        print(
            row.scenario["branch"],
            row.answer["plan"],
            row.agent_files("plan")["loaves.txt"].strip(),
            row.answer["quantity"],
        )


def run(directory, env_file):
    directory.mkdir(mode=0o700, parents=True)
    runtime = AgentRuntime(
        sandbox=ModalSandbox(env_file=env_file),
        harness=Pi(
            builtin_tools=("read", "write"), trace_files=("loaves.txt", "sales.csv")
        ),
        max_tool_calls=12,
    )
    job = bakery().by(Model("claude-haiku-4-5", service_name="anthropic"))
    results = job.run(
        agent_runtime=runtime.fork(after="plan", branches=BRANCHES),
        max_concurrency=3,
    )
    results.git.save(directory / "results.ep", sync_coop=False)
    results.export_agent_replay(directory / "replay.html")
    check(results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--env-file", type=Path, required=True)
    args = parser.parse_args()
    run(args.directory, args.env_file)
