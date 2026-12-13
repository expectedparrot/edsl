"""Local, serial exploration of survey bindings and recorded state events."""

from __future__ import annotations

import json
import re
from copy import copy
from dataclasses import dataclass
from importlib import import_module
from types import SimpleNamespace

from .dsl import Machine
from .dsl_runtime import default_runtime
from .model import (
    SharedState,
    StateRead,
    canonical_json,
    resolve_read,
    resolve_write,
    step_to_dict,
)
from .steps import StepContext
from .visualization import _effect_label, _value, _type


@dataclass(frozen=True)
class ParallelExample:
    module: str
    question: str
    command: str
    receipt: str
    choices: tuple


PARALLEL = {
    "parallel_booking": ParallelExample(
        "appointment_booking", "slot", "hold", "hold_status", ("09:00", "09:00")
    ),
    "parallel_quota": ParallelExample(
        "survey_quota", "respondent_type", "screen", "quota_gate", ("A", "A")
    ),
    "parallel_market": ParallelExample(
        "posted_price_market", "quantity", "buy", "order_receipt", (2, 1)
    ),
    "parallel_poll": ParallelExample(
        "activity_poll", "activity", "vote", "votes_for_choice", ("hike", "sailing")
    ),
}

EXAMPLES = (
    "appointment_booking",
    *PARALLEL,
    "balanced_assignment",
    "second_price_auction",
    "posted_price_market",
    "survey_quota",
    "team_formation",
    "reason_discovery",
    "pairwise_comparisons",
    "price_elicitation",
    "uniform_price_auction",
    "question_coverage",
    "ultimatum_game",
    "activity_poll",
    "crowdfunding",
    "survey_statistics",
)


def describe(machine):
    def command(spec):
        return dict(
            inputs={k: _type(v) for k, v in spec.inputs.items()},
            require=_value(spec.require) if spec.require is not None else None,
            effects=[_effect_label(e, detail=True) for e in spec.effects],
        )

    return dict(
        name=machine.name,
        definition=machine.to_dict(),
        constants=machine.constants,
        commands={k: command(v) for k, v in machine.commands.items()},
        view={k: _value(v) for k, v in machine.view.items()},
        complete_when=_value(machine.complete_when)
        if machine.complete_when is not None
        else None,
        close=[_effect_label(e, detail=True) for e in machine.close_effects],
    )


def survey_flow(survey):
    """Match the runner's before-write, read, question, after-write ordering."""
    for q in survey.questions:
        name = q.question_name
        for step in survey._state_before_writes.get(name, []):
            yield name, step
        for step in survey._state_reads.get(name, []):
            yield name, step
        yield name, q
        for step in survey._state_writes.get(name, []):
            yield name, step


def agent_keys(data):
    if isinstance(data, dict):
        path = data.get("$current", [])
        if len(path) == 2 and path[0] == "agent":
            yield path[1]
        for value in data.values():
            yield from agent_keys(value)
    elif isinstance(data, list):
        for item in data:
            yield from agent_keys(item)


def agent_context(agent):
    """The agent's traits plus its saved name, as the runner exposes them."""
    traits = dict(agent.traits)
    if agent.name:
        traits.setdefault("name", agent.name)
    return traits


def answer_codes(question):
    """The codes a respondent answers with, in displayed order, or None."""
    options = getattr(question, "question_options", None)
    if not isinstance(options, list) or getattr(
        question, "probabilistic_response", None
    ):
        return None
    if question.question_type == "multiple_choice":
        return question.enumeration.codes_for(len(options))
    if question.question_type == "checkbox" and question.use_code:
        return list(range(len(options)))
    return None


def validated_answer(question, value):
    """Check an answer and return what Results would record.

    A coded question accepts the labels the browser shows or the codes a model
    gives, and records labels. A value that is both is read as a label.
    """
    codes = answer_codes(question)
    if codes is None:
        return question._validate_answer({"answer": value})["answer"]
    labels = [str(option) for option in question.question_options]
    multiple = question.question_type == "checkbox"
    picked = value if multiple else [value]
    if isinstance(picked, list) and all(str(v) in labels for v in picked):
        picked = [codes[labels.index(str(v))] for v in picked]
        value = picked if multiple else picked[0]
    answer = question._validate_answer({"answer": value})["answer"]
    try:
        chosen = [labels[codes.index(c)] for c in (answer if multiple else [answer])]
    except ValueError:
        raise ValueError(
            f"Choose a displayed option for {question.question_name}"
        ) from None
    return chosen if multiple else chosen[0]


def people_for(job):
    # AssignmentPlan installs defaults on its owner. Leave the caller untouched.
    local = copy(job)
    pairs = dict.fromkeys((a, s) for a, s, _ in local.assignment_plan.iter_indices())
    return [
        dict(traits=agent_context(local.agents[a]), scenario=dict(local.scenarios[s]))
        for a, s in pairs
    ]


class Explorer:
    """Immutable source. Every request gets isolated state and a fresh event log."""

    @classmethod
    def example(cls, name):
        if name not in EXAMPLES:
            raise ValueError("Unknown example")
        parallel = PARALLEL.get(name)
        module_name = parallel.module if parallel else name
        module = import_module(f"edsl.examples.shared_state.{module_name}")
        kwargs = {"quota_a": 1, "quota_b": 1} if name == "parallel_quota" else {}
        survey, _, *schedule = module.build_survey(**kwargs)
        people = [dict(traits=dict(a.traits)) for a in module.demo_agents()]
        if hasattr(module, "DEMO_SECONDS"):
            for person, seconds in zip(people, module.DEMO_SECONDS, strict=True):
                person["script_seconds"] = seconds
        if parallel:
            people = people[:2]
            for index, person in enumerate(people):
                traits = person["traits"]
                traits["turn"] = index
                traits["respondent_id"] = traits.get("buyer_id", ("Ari", "Bo")[index])
                if name == "parallel_booking":
                    traits["decision"] = "Confirm"
                person["answers"] = {parallel.question: parallel.choices[index]}
        instance = cls(survey, people=people)
        instance.parallel = parallel
        instance.demo = module.demo_answer
        instance.title = name.replace("_", " ").title()
        instance.stop = getattr(schedule[0], "stop_when", None) if schedule else None
        return instance

    def __init__(self, source, *, people=None):
        from edsl import Jobs, Results, Survey

        self.parallel = None
        self.demo = self.stop = None
        self.flow = []
        self.machines = {}
        self.steps = {}
        self.results = None
        self.survey = None
        if people is not None:
            if isinstance(source, (Machine, Results)):
                raise ValueError("Participants require a Survey or Jobs source.")
            self.validate_people(people)
        self.people = people
        self.runtime = default_runtime()
        if isinstance(source, Machine):
            source.validate()
            self.mode = "machine"
            self.machines["machine"] = source
            self.title = source.name
            return
        if isinstance(source, Results):
            self.mode = "replay"
            self.results = source
            self.title = "Recorded session"
            if not (source.shared_state or {}).get("bindings"):
                raise ValueError("Results contain no shared-state events")
            for binding in source.shared_state["bindings"]:
                for target, m in SharedState.from_dict(
                    binding["definition"]
                ).machines.items():
                    self.machines[self.key(binding["state_id"], target)] = m
            return
        if isinstance(source, Jobs):
            if people is None:
                self.people = people_for(source)
            source = source.survey
        if not isinstance(source, Survey):
            raise ValueError("Expected a Machine, Survey, Jobs or Results")
        self.survey = source
        self.mode = "survey"
        keys = set()
        rules = source.rule_collection.to_dict()["rules"]
        for name, step in survey_flow(source):
            idx = len(self.flow)
            self.steps.setdefault(name, []).append((idx, step))
            if hasattr(step, "definition"):
                key = self.key(step.state_id, step.target)
                machine = step.definition.machines[step.target]
                if (
                    key in self.machines
                    and self.machines[key].to_dict() != machine.to_dict()
                ):
                    raise ValueError("Conflicting state definitions")
                self.machines[key] = machine
                data = step_to_dict(step)
                data.pop("definition")
                keys.update(agent_keys(data))
                kind = "read" if isinstance(step, StateRead) else "write"
                self.flow.append(
                    dict(
                        kind=kind,
                        label=getattr(step, "command", step.target),
                        machine=key,
                        detail=data,
                    )
                )
            else:
                self.flow.append(
                    dict(
                        kind="compute"
                        if step.question_type == "compute"
                        else "question",
                        label=name,
                        detail=step.to_dict(add_edsl_version=False),
                        rules=[
                            r
                            for r in rules
                            if r["current_q"] == source.question_names.index(name)
                            and r["priority"] >= 0
                        ],
                    )
                )
        if not self.machines:
            raise ValueError("This survey has no shared-state bindings")
        self.title = source.name or next(iter(self.machines.values())).name
        if self.people is None:
            for rule in rules:
                keys.update(re.findall(r"\bagent\.(\w+)", rule["expression"]))
            self.people = [
                dict(
                    traits={k: "" for k in sorted(keys)},
                    scenario={},
                    round=1,
                    answers={},
                )
            ]

    @staticmethod
    def key(state_id, target):
        return canonical_json([state_id, target])

    def info(self):
        return dict(
            mode=self.mode,
            title=self.title,
            flow=self.flow,
            people=self.people,
            scripted=self.demo is not None,
            parallel=bool(self.parallel),
            race={"question": self.parallel.question, "command": self.parallel.command}
            if self.parallel
            else None,
            timed=any(
                ["run", "elapsed_seconds"] == value.get("$current")
                for step in self.flow
                if step["kind"] == "write"
                for value in step["detail"].get("inputs", {}).values()
                if isinstance(value, dict)
            ),
            machines={k: describe(m) for k, m in self.machines.items()},
        )

    @staticmethod
    def validate_people(people):
        if not isinstance(people, list) or not people:
            raise ValueError("Supply a nonempty list of participants.")
        for i, person in enumerate(people, 1):
            if not isinstance(person, dict) or any(
                not isinstance(person.get(key, {}), dict)
                for key in ("traits", "scenario", "answers")
            ):
                raise ValueError(
                    f"Participant {i} must be an object with optional traits, scenario and answers objects."
                )

    def simulate(self, people=None, commands=None, auto=False):
        if self.results is not None:
            return self.replay()
        if people is not None:
            self.validate_people(people)
        if self.parallel:
            return self._parallel_interviews(self.people if people is None else people)
        run = Simulation(self)
        if self.mode == "machine":
            run.machine(commands or [])
        else:
            for index, person in enumerate(self.people if people is None else people):
                if not run.interview(index, person, auto):
                    break
        return run.events

    def _parallel_interviews(self, people):
        """Interleave two live interviews at reproducible scheduling boundaries.

        Each cursor owns its read cache, answers and route. Only the state and
        version dictionaries are shared. Each command is an atomic step.
        """
        if len(people) != 2:
            raise ValueError("Parallel playback requires two participants")
        first, second = Simulation(self), Simulation(self)
        second.states = first.states
        second.versions = first.versions
        cursors = [
            run.steps(i, people[i], True) for i, run in enumerate((first, second))
        ]
        events = []

        def through(cursor, kind, label):
            for event in cursor:
                events.append(event)
                if event["kind"] == kind and event["label"] == label:
                    return
            raise ValueError(f"Expected {label} in parallel interview")

        # Each participant chooses before the first competing write.
        for cursor in cursors:
            through(cursor, "question", self.parallel.question)
        order = sorted(range(2), key=lambda i: people[i]["traits"]["turn"])
        for i in order:
            through(cursors[i], "write", self.parallel.command)
        for i in order:
            through(cursors[i], "compute", self.parallel.receipt)
        for i in order:
            for event in cursors[i]:
                # Another interview may have committed since this cursor's read.
                # The machine snapshot advances, but its observed view stays put.
                if event["kind"] == "question":
                    event.update(
                        {k: events[-1][k] for k in ("state", "version", "complete")}
                    )
                events.append(event)
        return events

    def replay(self):
        """Keep recorded read versions and views even when the current state is newer."""
        observed = {}
        for row in self.results:
            for name, attr in (row.get("question_to_attributes") or {}).items():
                reads = (attr.get("presentation") or {}).get("shared_state_reads", [])
                for read in reads:
                    observed.setdefault(read["read_id"], []).append(
                        dict(
                            question=name,
                            text=attr.get("question_text"),
                            options=attr.get("question_options"),
                            answer=row.answer.get(name),
                        )
                    )
        events = []
        for binding in self.results.shared_state["bindings"]:
            states = {
                canonical_json(s["scope"]): s["state"]
                for s in binding["entry_snapshots"]
            }
            for e in binding["events"]:
                scope = canonical_json(e["scope"])
                target = e["target"]
                prior = states.get(scope, {}).get(target)
                if "state" in e:
                    states[scope] = e["state"]
                events.append(
                    dict(
                        kind=e["kind"],
                        label=e.get("command", target),
                        machine=self.key(binding["state_id"], target),
                        scope=e["scope"],
                        version=e.get("version"),
                        before=prior,
                        state=states.get(scope, {}).get(target),
                        view=e.get("value"),
                        status=e.get("status"),
                        inputs=e.get("inputs"),
                        reason=e.get("reason_code"),
                        timestamp=e.get("timestamp"),
                        execution=e.get("execution_id"),
                        observed=observed.get(e.get("read_id"), []),
                    )
                )
        if not events:
            raise ValueError("No events were recorded")
        return events


class Simulation:
    def __init__(self, explorer):
        self.source = explorer
        self.runtime = explorer.runtime
        self.events = []
        self.states = {}
        self.versions = {}
        self.views = {}
        self.active = {}
        self.person = 0

    def emit(self, kind, label, **data):
        if len(self.events) >= 5000:
            raise ValueError("Limit reached. Try a smaller participant list.")
        self.events.append(
            dict(self.active, kind=kind, label=label, person=self.person, **data)
        )

    def action(self, key, scope, current, command=None, inputs=None, idx=None):
        spec = self.source.machines[key]
        space = canonical_json(scope)
        address = (key, space)
        version_key = (json.loads(key)[0] if key != "machine" else key, space)
        if address not in self.states:
            self.states[address] = self.runtime.initial_state(spec)
        state = self.states[address]
        version = self.versions.get(version_key, 0)
        info = {}
        if command is None:
            self.views[key] = self.runtime.render_view(spec, state, current=current)
        else:
            if command == "$close":
                result = self.runtime.close_result(spec, state)
            else:
                result = self.runtime.execute(
                    spec, state, command, inputs, current=current
                )
            info = dict(result.event)
            info["before"] = state
            if (
                command != "$close"
                and spec.commands[command].require is not None
                and not info["reason_code"]
            ):
                info["passed"] = not any(
                    o.get("status") == "requirement_not_met" for o in info["outcomes"]
                )
            if info.get("reason_code"):
                info["reason"] = info["reason_code"]
            self.states[address] = state = result.state
            self.versions[version_key] = version = version + 1
        self.active = dict(
            machine=key,
            scope=scope,
            state=state,
            version=version,
            complete=self.runtime.complete(spec, state),
            view=self.views.get(key),
        )
        self.emit("write" if command else "read", command or spec.name, idx=idx, **info)

    def machine(self, commands):
        # A standalone view can require attributes supplied by the user.
        initial = commands[0] if commands else {}
        try:
            self.action(
                "machine", initial.get("scope", "local"), initial.get("current", {})
            )
        except (ValueError, KeyError) as exc:
            spec = self.source.machines["machine"]
            self.emit(
                "initial",
                spec.name,
                machine="machine",
                state=self.runtime.initial_state(spec),
                scope=initial.get("scope", "local"),
                version=0,
                reason=str(exc),
            )
        for i, item in enumerate(commands):
            self.person = i
            current = item.get("current", {})
            scope = item.get("scope", "local")
            self.action(
                "machine", scope, current, item["command"], item.get("inputs", {})
            )
            self.action("machine", scope, current)

    def interview(self, index, person, auto):
        for _ in self.steps(index, person, auto):
            pass
        return not (
            self.events
            and self.events[-1]["kind"] == "question"
            and "answer" not in self.events[-1]
        )

    def steps(self, index, person, auto):
        from edsl.surveys.ordered_route import OrderedRoute
        from .model import resolve

        survey = self.source.survey
        traits = person.get("traits", {})
        scenario = person.get("scenario", {})
        answers = {}
        run_context = {"round": person.get("round", 1)}
        elapsed = person.get("elapsed_seconds")
        if auto and elapsed is None and "script_seconds" in person:
            elapsed = person["script_seconds"]
        if elapsed is not None:
            run_context["elapsed_seconds"] = elapsed
        context = StepContext(
            answers=answers,
            interview_id=f"interview-{index + 1}",
            agent_traits=traits,
            run_context=run_context,
        )
        stop = self.source.stop
        if stop is not None:
            key = self.source.key(stop.state_id, stop.target)
            state = self.states.get((key, canonical_json(resolve(stop.scope, context))))
            if state is not None and self.runtime.complete(
                self.source.machines[key], state
            ):
                return True
        self.person = index
        self.views = {}
        self.active = {}
        # Questions can precede the first read (e.g. balanced assignment).
        # Show internal state without manufacturing a participant observation.
        for group in self.source.steps.values():
            step = next((s for _, s in group if hasattr(s, "definition")), None)
            if step is not None:
                from .exceptions import SharedStateResolutionError

                try:
                    scope = resolve(step.scope, context)
                except SharedStateResolutionError:
                    break
                key = self.source.key(step.state_id, step.target)
                spec = self.source.machines[key]
                space = canonical_json(scope)
                state = self.states.get((key, space))
                if state is None:
                    state = self.runtime.initial_state(spec)
                self.active = dict(
                    machine=key,
                    scope=scope,
                    state=state,
                    version=self.versions.get((step.state_id, space), 0),
                    complete=self.runtime.complete(spec, state),
                )
                break
        view = {}
        route = {
            **scenario,
            **{f"agent.{k}": v for k, v in traits.items()},
            **{f"scenario.{k}": v for k, v in scenario.items()},
        }
        seed = person.get("seed", index + 1)
        plan = survey.draw_question_plan(sampling_seed=seed, order_seed=seed)
        navigator = OrderedRoute(survey, plan["order"], plan["unselected"])
        name = navigator.first(route)
        visited = set()
        while name is not None:
            question = survey[name]
            if name in visited:
                raise ValueError(f"Routing loop at {name}")
            visited.add(name)
            for idx, step in self.source.steps[name]:
                if hasattr(step, "question_type"):
                    env = {
                        **scenario,
                        "scenario": scenario,
                        "agent": traits,
                        "run": context.run_context,
                        "shared_state": view,
                        **{k: {"answer": v} for k, v in answers.items()},
                    }
                    info = dict(idx=idx, type=question.question_type)
                    if question.question_type == "compute":
                        # A computed value can be empty, which a rendered
                        # question's text cannot.
                        rendered = question.render(env, return_dict=True)
                        info.update(text=rendered["question_text"], options=None)
                        value = question.answer_question_directly(env)["answer"]
                        kind = "compute"
                    else:
                        q = self.render(question, env, seed)
                        options = getattr(q, "question_options", None)
                        if answer_codes(q) is not None:
                            # Coded answers are recorded as these labels.
                            options = [str(option) for option in options]
                        info.update(text=q.question_text, options=options)
                        kind = "question"
                        if name in person.get("answers", {}):
                            value = person["answers"][name]
                        elif auto and self.source.demo:
                            value = self.source.demo(
                                SimpleNamespace(traits=traits),
                                q,
                                {**scenario, "shared_state": view},
                            )
                        else:
                            self.emit(kind, name, **info)
                            yield self.events[-1]
                            return
                        value = validated_answer(q, value)
                    self.emit(kind, name, answer=value, **info)
                    answers[name] = value
                    route[f"{name}.answer"] = value
                else:
                    read = isinstance(step, StateRead)
                    op = (resolve_read if read else resolve_write)(step, context)
                    key = self.source.key(step.state_id, step.target)
                    self.action(
                        key,
                        op.scope.value,
                        op.runtime_context,
                        None if read else op.command,
                        None if read else op.inputs,
                        idx,
                    )
                    if read:
                        view[step.target] = self.views[key]
                yield self.events[-1]
            name = navigator.next(name, route)
            self.events[-1]["next"] = name

    def render(self, question, env, seed):
        from edsl.runner.service import JobService

        q = question.render(env)
        options = getattr(q, "question_options", None)
        name = q.question_name
        scale = self.source.survey.scale_direction_randomization or {}
        if name in scale.get("questions", []):
            import random

            if random.Random(f"{seed}:{name}").choice([False, True]):
                q.__dict__["_question_options"] = list(reversed(options))
        elif isinstance(options, list) and (
            (sample_size := getattr(q, "option_sample_size", None))
            or name in self.source.survey.questions_to_randomize
        ):
            pins = self.source.survey.options_to_pin.get(name, [])
            if pins and sample_size:
                raise ValueError("Cannot combine sampling with pinned choices")
            draw = {
                "pin_options": pins,
                "seed": f"{seed}:{name}",
                "sample_size": sample_size,
            }
            definition = SimpleNamespace(
                question_option_permutations={},
                question_option_randomizations={name: draw},
            )
            q.question_options = JobService._resolve_interview_options(
                q.to_dict(), definition, {}, env
            )
        return q
