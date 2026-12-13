"""Continuous trading through the workflow's current observation and submission APIs."""

from tempfile import TemporaryDirectory

from .template_explorer import TemplateExplorer


class AuctionExplorer(TemplateExplorer):
    title = "Continuous Double Auction"
    template = "continuous-double-auction"
    demo_name = "four-trades"
    cases = (
        "resting-ask",
        "resting-bid",
        "better-price-first",
        "earlier-order-first",
        "cancel-and-reprice",
        "reject-second-open-order",
        "fractional-price",
    )

    def __init__(self):
        from edsl.workflows.templates import load_template

        self.source = load_template(self.template)
        self.experiment = self.source.expand()
        self.people = [
            dict(traits=dict(respondent_id=a.traits["slot"], role=a.traits["role"]))
            for a in self.experiment.agents
        ]
        step = self.experiment.workflow.steps[0]
        self.binding = step.reads[0]
        self.machine = self.experiment.states[0].definition.machines[
            self.binding.target
        ]
        self.flow = []
        self._add_operation("read", self.binding.target, self.binding)
        # Both questions are submitted atomically with one live observation.
        self.flow.append(
            dict(
                kind="question",
                label="order",
                detail={
                    "question_text": step.metadata["live_observation"]["text"],
                    "fields": [
                        step.survey[name].to_dict(add_edsl_version=False)
                        for name in ("action", "price")
                    ],
                },
            )
        )
        self._add_operation("write", "act", step.writes[0])

    def info(self):
        return dict(super().info(), auctionCases=[self.demo_name, *self.cases])

    def _script(self, name):
        if name == self.demo_name:
            orders = [
                (2, 40),
                (3, 55),
                (0, 65),
                (1, 55),
                (0, 70),
                (3, 60),
                (1, 45),
                (2, 45),
            ]
            return [dict(trader=i, action="Post", price=p) for i, p in orders] + [
                dict(trader=i, action="Finish", price=0) for i in range(4)
            ]
        if name not in self.cases:
            raise ValueError("Unknown auction scenario")
        _, case = self.source.rehearsal(name)
        ids = [a.name for a in self.experiment.agents]
        return [
            dict(trader=ids.index(row["participant"]), **row["answers"])
            for row in case["responses"]
            if "action" in row["answers"]
        ]

    def simulate(self, people=None, commands=None, auto=False):
        from edsl.workflows.live import LiveWorkflow

        commands = commands or []
        if auto:
            commands = self._script(
                commands[0]["script"] if commands else self.demo_name
            )
        if (
            not isinstance(commands, list)
            or len(commands) > len(self.people) * self.machine.constants["action_limit"]
        ):
            raise ValueError("Invalid trading history")
        with TemporaryDirectory(prefix="edsl-auction-") as root:
            run = LiveWorkflow(self.experiment, root)
            try:
                return self._trade(run, commands)
            finally:
                run.close()

    def _trade(self, run, commands):
        target = self.binding.target
        backend = run.backends[self.binding.state_id]
        events = []
        state = backend.snapshot(self.binding.scope).state[target]["market"]
        for index in range(len(commands) + 1):
            if all(state["done"].values()):
                if index < len(commands):
                    raise ValueError("Trading has ended")
                self._settle(run, events)
                break
            active = [
                i
                for i, a in enumerate(self.experiment.agents)
                if not state["done"][a.traits["slot"]]
            ]
            cmd = commands[index] if index < len(commands) else {}
            trader = cmd.get("trader", 2 if not index else active[0])
            if type(trader) is not int or trader not in active:
                raise ValueError("Select an active trader")
            agent = self.experiment.agents[trader]
            slot = agent.traits["slot"]
            (item,) = run.snapshot(agent.name)["items"]
            obs = run.coordinator.observe(item["id"])
            base = dict(
                machine=target,
                person=trader,
                scope=self.binding.scope,
                state=state,
                view=obs["shared_state"][target],
                version=obs["state_versions"][target],
                step=item["step"],
                complete=False,
            )
            events.append(dict(base, idx=0, kind="read", label=target))
            action, price = item["questions"]
            question = dict(
                base,
                idx=1,
                kind="question",
                label="order",
                type="order",
                text=action["question_text"] + "\n" + price["question_text"],
                options=action["question_options"],
                private_value=agent.traits["private_value"],
            )
            events.append(question)
            if "action" not in cmd:
                if index < len(commands) - 1:
                    raise ValueError("Missing order in trading history")
                break
            answer = {"action": cmd["action"], "price": cmd.get("price", 0)}
            run.submit(agent.name, item["id"], answer, observation_id=obs["id"])
            question["answer"] = answer
            before = state
            state = backend.snapshot(self.binding.scope).state[target]["market"]
            receipt = next(
                x for x in reversed(backend.history()) if x["kind"] == "write"
            )
            events.append(
                dict(
                    base,
                    idx=2,
                    kind="write",
                    label="act",
                    inputs=receipt["inputs"],
                    before=before,
                    state=state,
                    version=receipt["version"],
                    next=None,
                    status=receipt["status"],
                    reason=state["last_result"][slot],
                    complete=all(state["done"].values()),
                )
            )
        return events

    def _settle(self, run, events):
        feedback = {}
        for agent in self.experiment.agents:
            (item,) = run.snapshot(agent.name)["items"]
            opened = run.store.rendered_item(item["id"])
            feedback[agent.traits["slot"]] = opened["shared_state"][
                self.binding.target
            ]["your_payoff"]
            run.submit(agent.name, item["id"], {"acknowledge": "Continue"})
        events[-1]["payoffs"] = feedback
