"""Drive the information-cascade template through the local workflow engine."""

from tempfile import TemporaryDirectory

from .explorer import Explorer, describe
from .model import step_to_dict


class CascadeExplorer(Explorer):
    """Each path replays immutable participant assignments in a fresh workflow."""

    title = "Information Cascade"
    mode = "workflow"
    parallel = None
    template = "information-cascade"
    case = "wrong-cascade"

    def __init__(self):
        from edsl.workflows.templates import load_template

        self.experiment, case = load_template(self.template).rehearsal(self.case)
        rows = case["responses"]
        self.decisions = [r for r in rows if "prediction" in r["answers"]]
        self.feedback = [r for r in rows if "acknowledge" in r["answers"]]
        self.people = [
            dict(traits=dict(respondent_id=f"Player {i}", role=f"Position {i}"))
            for i in range(1, len(self.decisions) + 1)
        ]
        step = self.experiment.workflow.steps[0]
        (read,) = step.reads
        (write,) = step.writes
        self.binding = read
        self.machine = self.experiment.states[0].definition.machines[read.target]
        self.flow = []
        for kind, label, op in (
            ("read", read.target, read),
            ("question", "prediction", step.survey["prediction"]),
            ("write", write.command, write),
        ):
            detail = (
                op.to_dict(add_edsl_version=False)
                if kind == "question"
                else step_to_dict(op)
            )
            detail.pop("definition", None)
            self.flow.append(
                dict(kind=kind, label=label, detail=detail, machine=read.target)
            )

    def info(self):
        return dict(
            mode="survey",
            title=self.title,
            people=self.people,
            flow=self.flow,
            template=self.template,
            scripted=True,
            parallel=False,
            machines={self.binding.target: describe(self.machine)},
        )

    def simulate(self, people=None, commands=None, auto=False):
        from edsl.workflows.live import LiveWorkflow

        people = self.people if people is None else people
        self.validate_people(people)
        if len(people) != len(self.decisions) or any(
            p["traits"] != fixed["traits"] for p, fixed in zip(people, self.people)
        ):
            raise ValueError("The experiment template fixes the participant order.")
        with TemporaryDirectory(prefix="edsl-cascade-") as root:
            run = LiveWorkflow(self.experiment, root)
            try:
                return self._play(run, people, auto)
            finally:
                run.close()

    @staticmethod
    def _item(run, row):
        items = run.snapshot(row["participant"])["items"]
        return next(item for item in items if item["step"] == row["step"])

    def _play(self, run, people, auto):
        events = []
        target = self.binding.target
        backend = run.backends[self.binding.state_id]
        for i, (row, person) in enumerate(zip(self.decisions, people)):
            item = self._item(run, row)
            opened = run.store.rendered_item(item["id"])
            view = opened["shared_state"][target]
            # Never send hidden draws or the urn to the browser before settlement.
            state = {
                "decisions": {
                    p["position"]: p["prediction"] for p in view["prior_predictions"]
                }
            }
            base = dict(
                person=i,
                machine=target,
                scope=self.binding.scope,
                version=opened["state_versions"][target],
                state=state,
                view=view,
                complete=False,
                step=row["step"],
            )
            events.append(dict(base, idx=0, kind="read", label=target))
            (q,) = item["questions"]
            question = dict(
                base,
                idx=1,
                kind="question",
                label=q["question_name"],
                text=q["question_text"],
                options=q["question_options"],
                type=q["question_type"],
            )
            events.append(question)
            answers = person.get("answers", {})
            if "prediction" in answers:
                answer = answers["prediction"]
            elif auto:
                answer = (
                    view["private_signal"]
                    if person.get("follow_signal")
                    else row["answers"]["prediction"]
                )
            else:
                return events
            run.submit(row["participant"], item["id"], {"prediction": answer})
            question["answer"] = answer
            writes = [event for event in backend.history() if event["kind"] == "write"]
            receipt = writes[-1]
            snapshot = backend.snapshot(self.binding.scope).state[target]
            closed = snapshot["closed"]
            events.append(
                dict(
                    base,
                    idx=2,
                    kind="write",
                    label=receipt["command"],
                    inputs=receipt["inputs"],
                    status=receipt["status"],
                    version=receipt["version"],
                    before=state,
                    next=None,
                    state=snapshot if closed else {"decisions": snapshot["decisions"]},
                    complete=closed,
                )
            )
        feedback = []
        for row in self.feedback:
            item = self._item(run, row)
            feedback.append(item["questions"][0]["question_text"])
            run.submit(row["participant"], item["id"], row["answers"])
        events[-1]["feedback"] = feedback
        return events
