"""A tool-enabled turn in a persistent, sandboxed interview."""

import re
from uuid import uuid4

from .question_free_text import QuestionFreeText


class QuestionAgentTask(QuestionFreeText):
    """Perform work in the interview sandbox, returning a summary and named files.

    `files` names a scenario FileTree used to seed the workspace once. All
    tasks in the same role share it. `outputs` are relative paths to snapshot
    when this turn finishes. A named `role` runs in its own persistent session.
    `inputs` maps local paths to earlier task outputs, for example
    `inputs={"submission.md": draft.output("report.md")}`.
    """

    question_type = "agent_task"
    _markdown_hint = "Sandboxed task with a text response"

    def __init__(
        self,
        question_name: str,
        question_text: str,
        *,
        files: str | None = None,
        outputs: list[str] | None = None,
        role: str = "main",
        inputs: dict[str, list[str]] | None = None,
        answering_instructions: str | None = None,
        question_presentation: str | None = None,
    ):
        from edsl.file_trees.file_tree import validate_path

        super().__init__(
            question_name, question_text, answering_instructions, question_presentation
        )
        if files is not None:
            match = re.fullmatch(r"{{\s*scenario\.(\w+)\s*}}", files)
            files = match[1] if match else files
            if not files.isidentifier() or files.startswith("_"):
                raise ValueError("files must name a scenario FileTree field")
        if outputs is not None and not isinstance(outputs, (list, tuple)):
            raise ValueError("outputs must be a list of relative paths")
        self._files = files
        self._outputs = [validate_path(path) for path in outputs or ()]
        if len(set(self._outputs)) != len(self._outputs):
            raise ValueError("Duplicate output path")

        if not isinstance(role, str) or not role.isidentifier() or role.startswith("_"):
            raise ValueError("role must be a public identifier")
        if role != "main":
            self._role = role
        if inputs is not None:
            from edsl.file_trees import FileTree

            if not isinstance(inputs, dict):
                raise TypeError("inputs must map destination paths to task outputs")
            # Reject ambiguous destinations before provisioning any sandbox.
            FileTree({path: "" for path in inputs})
            for ref in inputs.values():
                if not (
                    isinstance(ref, (tuple, list))
                    and len(ref) == 2
                    and isinstance(ref[0], str)
                    and ref[0].isidentifier()
                ):
                    raise ValueError("Expected a task output [question_name, path]")
                validate_path(ref[1])
            if inputs:
                self._inputs = {path: list(ref) for path, ref in inputs.items()}

    @property
    def role(self):
        return getattr(self, "_role", "main")

    @property
    def inputs(self):
        return {path: ref.copy() for path, ref in getattr(self, "_inputs", {}).items()}

    def output(self, path: str | None = None) -> list[str]:
        """Reference an accepted output. Omit the path for a single-output task."""
        if path is None and len(self._outputs) == 1:
            path = self._outputs[0]
        if path not in self._outputs:
            raise ValueError(f"Choose a declared output of {self.question_name!r}")
        return [self.question_name, path]

    @property
    def parameters(self):
        return super().parameters | ({self.files} if self.files else set())

    @property
    def files(self):
        return self._files

    @property
    def outputs(self):
        return list(self._outputs)

    @classmethod
    def example(cls, randomize: bool = False):
        return cls(
            question_name="report",
            question_text="Write a short report in report.md and summarize it."
            + (f" Reference {uuid4()}." if randomize else ""),
            outputs=["report.md"],
        )

    @classmethod
    def example_results(cls):
        """A synthetic, offline illustration. Never provision a sandbox for examples."""
        from edsl import Agent, FileTree, Model, Results, Scenario
        from edsl.results import Result

        q = cls.example()
        survey = q.to_survey()
        snapshot = FileTree({"report.md": "# Example report\n"})
        session = {
            "status": "finished",
            "events": [
                dict(event="start", elapsed=0, harness="Example", sandbox="Simulated"),
                dict(
                    event="question",
                    elapsed=0,
                    question=q.question_name,
                    text=q.question_text,
                    sandbox_access=True,
                ),
                dict(event="answered", elapsed=0, question=q.question_name),
                dict(event="finished", elapsed=0),
            ],
            "model_calls": 0,
            "tool_calls": 0,
            "estimated_model_cost_usd": None,
            "files": {q.question_name: snapshot.to_dict()},
        }
        row = Result(
            agent=Agent(),
            scenario=Scenario(),
            model=Model("test"),
            iteration=0,
            survey=survey,
            answer={q.question_name: "Example report."},
            metadata={"agent_session": session},
        )
        return Results(survey=survey, data=[row])
