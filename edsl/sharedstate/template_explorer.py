"""Drive decision and feedback templates through the local workflow engine."""

from tempfile import TemporaryDirectory

from .explorer import Explorer, describe
from .model import step_to_dict


class TemplateExplorer(Explorer):
    """Each path replays immutable participant assignments in a fresh workflow."""

    mode = "workflow"
    parallel = None

    def __init__(self):
        from edsl.workflows.templates import load_template

        self.experiment, case = load_template(self.template).rehearsal(self.case)
        rows = case["responses"]
        self.decisions = []
        self.feedback = {}
        for row in rows:
            if "acknowledge" in row["answers"]:
                self.feedback.setdefault(len(self.decisions) - 1, []).append(row)
            else:
                self.decisions.append(row)
        self.people = self.participants()
        steps = {s.name: s for s in self.experiment.workflow.steps}
        self.binding = steps[self.decisions[0]["step"]].writes[0]
        self.machine = self.experiment.states[0].definition.machines[
            self.binding.target
        ]
        self.flow = []
        self.phases = {}
        for row in self.decisions:
            step = steps[row["step"]]
            (name,) = step.survey.question_names
            if name in self.phases:
                continue
            for read in step.reads:
                self._add_operation("read", read.target, read)
            self.phases[name] = len(self.flow)
            self._add_operation("question", name, step.survey[name])
            (write,) = step.writes
            self._add_operation("write", write.command, write)

    def _add_operation(self, kind, label, op):
        detail = (
            op.to_dict(add_edsl_version=False)
            if kind == "question"
            else step_to_dict(op)
        )
        detail.pop("definition", None)
        self.flow.append(
            dict(kind=kind, label=label, detail=detail, machine=self.binding.target)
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
        with TemporaryDirectory(prefix="edsl-template-") as root:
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
            (q,) = item["questions"]
            name = q["question_name"]
            idx = self.phases[name]
            view = opened["shared_state"].get(target)
            state = self.visible_state(
                backend.snapshot(self.binding.scope).state[target]
            )
            base = dict(
                person=i,
                machine=target,
                scope=self.binding.scope,
                version=opened["state_versions"].get(target, 0),
                state=state,
                view=view,
                complete=False,
                step=row["step"],
            )
            if view is not None:
                events.append(dict(base, idx=idx - 1, kind="read", label=target))
            question = dict(
                base,
                idx=idx,
                kind="question",
                label=q["question_name"],
                text=q["question_text"],
                options=q.get("question_options"),
                type=q["question_type"],
            )
            events.append(question)
            answers = person.get("answers", {})
            if name in answers:
                answer = answers[name]
            elif auto:
                answer = self.scripted_answer(person, row, view, i)
            else:
                return events
            run.submit(row["participant"], item["id"], {name: answer})
            question["answer"] = answer
            writes = [event for event in backend.history() if event["kind"] == "write"]
            receipt = writes[-1]
            snapshot = backend.snapshot(self.binding.scope).state[target]
            closed = i + 1 == len(self.decisions)
            events.append(
                dict(
                    base,
                    idx=idx + 1,
                    kind="write",
                    label=receipt["command"],
                    inputs=receipt["inputs"],
                    status=receipt["status"],
                    version=receipt["version"],
                    before=state,
                    next=None,
                    state=self.visible_state(snapshot),
                    complete=closed,
                )
            )
            if i in self.feedback:
                feedback = []
                for reply in self.feedback[i]:
                    form = self._item(run, reply)
                    feedback.append(form["questions"][0]["question_text"])
                    run.submit(reply["participant"], form["id"], reply["answers"])
                events[-1]["feedback"] = feedback
        return events


class CascadeExplorer(TemplateExplorer):
    title = "Information Cascade"
    template = "information-cascade"
    case = "wrong-cascade"
    question = "prediction"

    def participants(self):
        self.batch_size = len(self.decisions)
        return [
            dict(traits=dict(respondent_id=f"Player {i}", role=f"Position {i}"))
            for i in range(1, self.batch_size + 1)
        ]

    @staticmethod
    def visible_state(state):
        return state if state["closed"] else {"decisions": state["decisions"]}

    def scripted_answer(self, person, row, view, i):
        return (
            view["private_signal"]
            if person.get("follow_signal")
            else row["answers"][self.question]
        )


class RepeatedGameExplorer(TemplateExplorer):
    """One or more decision phases per round, followed by individual feedback."""

    def __init__(self):
        from edsl.workflows.templates import load_template

        super().__init__()
        template = load_template(self.template)
        self.scripts = {}
        for case in template.definition["rehearsals"]:
            if case.get("parameters"):
                continue
            _, expanded = template.rehearsal(case["name"])
            self.scripts[case["name"]] = [
                row["answers"]
                for row in expanded["responses"]
                if "acknowledge" not in row["answers"]
            ]

    def participants(self):
        ids = list(dict.fromkeys(row["participant"] for row in self.decisions))
        self.batch_size = min(self.feedback) + 1
        return [
            dict(
                round=i // self.batch_size + 1,
                traits=dict(
                    respondent_id=f"Player {ids.index(row['participant']) + 1}"
                ),
            )
            for i, row in enumerate(self.decisions)
        ]

    def info(self):
        return dict(super().info(), scripts=list(self.scripts), defaultScript=self.case)

    def scripted_answer(self, person, row, view, i):
        (name,) = row["answers"]
        return self.scripts[person.get("script", self.case)][i][name]


class PondExplorer(RepeatedGameExplorer):
    title = "Common Pool Resource"
    template = "common-pool-resource"
    case = "sustainable"

    @staticmethod
    def visible_state(state):
        # Show how many sealed requests arrived without publishing their values.
        return {
            **{k: v for k, v in state.items() if k != "requests"},
            "sealed": len(state["requests"]),
        }


class PublicGoodsExplorer(RepeatedGameExplorer):
    title = "Public Goods with Punishment"
    template = "public-goods-punishment"
    case = "targeted"

    def participants(self):
        people = super().participants()
        for p, row in zip(people, self.decisions):
            p["traits"]["role"] = (
                "Contribute" if "contribution" in row["answers"] else "Assign points"
            )
        return people

    def visible_state(self, state):
        # Simultaneous choices are only released once a phase is settled.
        public = len(state["contributions"]) == len(self.machine.constants["roster"])
        return {
            **state,
            "contributions": state["contributions"] if public else {},
            "sealed": len(state["punishments"] if public else state["contributions"]),
            "punishments": {},
        }
