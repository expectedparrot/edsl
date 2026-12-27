"""Causal studies of private decisions or measurements from simulation plans."""

from copy import deepcopy
from dataclasses import dataclass, field as dataclass_field
import json
import math
import re

from ..dsl import Machine, Command, StateType, arg, assign, field, state_field
from .causal import Hypothesis, _Serializable, _number
from .decisions import Decisions, decision_spec
from .plan import Ask, Call, Param, Simulation, View


_PROMPT = """Translate this claim into a one-shot social science experiment.
CLAIM
{{ claim }}
END CLAIM

Write JSON only. Include each participant's choice as a separate decision in temporal order. Independently varied facts are treatments. An action like an offer or request is a decision, never a treatment or an automatic copy of a private value. Give each treatment 4 plausible numerical levels. Use compatible units for payoffs. Set relevant monetary amounts on comparable scales.
Each actor sees only variables in their observes list. Later actors can observe earlier actions by name. Respect all information restrictions in the claim. Do not share private values with other participants. Parents are hypothesized direct influences selected from observes, each signed positive, negative or unknown. Include at least one per action. Use short snake_case names.
Each question should state a role, stakes and choice. Never put variables, substitutions, braces or template syntax in a question. EDSL appends the realized values with their descriptions. Do not tell participants the claim, signs or how to act. Supply meaningful option labels and numeric scores, 0 and 1 for binary decisions or 5 realistic values for amounts.
Example format for a different situation:
{
 "treatments": {
  "distance":{"description":"Travel distance in kilometers","levels":[1,3,5,10]},
  "stock":{"description":"Remaining inventory in units","levels":[1,2,3,4]}
 },
 "decisions":[
  {"actor":"shopper","name":"order","description":"Order size in units","question":"You are a shopper traveling to a store. Choose how much to order to cover a week of consumption in one trip.","observes":["distance"],"options":{"One unit":1,"Two units":2,"Three units":3,"Four units":4,"Five units":5},"parents":{"distance":"positive"}},
  {"actor":"shop","name":"accept","description":"Order accepted","question":"You run a store and can only fill an order in full. Decide whether to accept it given current stock.","observes":["order","stock"],"options":{"Reject":0,"Accept":1},"parents":{"order":"negative","stock":"positive"}}
 ]
}
Now output the complete design for this claim:
{{ claim }}
"""


def _identifier(name):
    if (
        not isinstance(name, str)
        or not re.fullmatch("[a-z][a-z0-9_]*", name)
        or name
        in {
            "param",
            "self",
            "agent",
            "scenario",
            "model",
            "intercept",
            "run_id",
            "round",
            "replicate",
            "seed",
            "rejections",
            "stop_reason",
            "member_index",
        }
    ):
        raise ValueError(f"Invalid study identifier {name!r}")


def _plain(value):
    # Only the compiler may introduce template variables. This includes
    # dynamically rendered option labels and descriptions in questions.
    if not isinstance(value, str) or not value.strip() or "{" in value or "}" in value:
        raise ValueError("Study text must be nonempty and free of template braces")


def _keys(value, keys):
    if not isinstance(value, dict) or value.keys() != set(keys):
        raise ValueError(f"Expected exactly these study fields: {sorted(keys)}")


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate field in study JSON")
    return data


@dataclass(frozen=True)
class CausalStudy(_Serializable):
    """Reviewable study, independent of the mechanism that generates its data.

    Use decisions to generate a sequence of participant questions, or outcomes
    to measure an existing simulation. In the latter case the plan itself
    specifies all actors, their information and the schedule.
    """

    text: str
    treatments: dict
    decisions: list = dataclass_field(default_factory=list)
    proposal: dict | None = None
    outcomes: list = dataclass_field(default_factory=list)

    @classmethod
    def propose(cls, text, *, model, cache=False):
        """Request one JSON design. No participant questions are run here."""
        from edsl import QuestionFreeText

        _plain(text)
        q = QuestionFreeText(question_name="design", question_text=_PROMPT)
        job = decision_spec(q.by(model))
        with Decisions(cache=cache) as client:
            raw = client._infer(job, {"claim": text})
        body = json.loads(raw, object_pairs_hook=_unique)
        _keys(body, ("treatments", "decisions"))
        return cls(text, **body, proposal=dict(job=job, response=raw))

    def __post_init__(self):
        for name in ("treatments", "decisions", "proposal", "outcomes"):
            object.__setattr__(self, name, deepcopy(getattr(self, name)))
        self._validate()

    def _validate(self):
        gaps = self.draft_issues(
            self.text, self.treatments, self.decisions, self.outcomes
        )
        if gaps:
            raise ValueError(f"Incomplete study {gaps}")
        # Reuse the causal compiler to check the complete equations.
        self.scm

    @staticmethod
    def draft_issues(text, treatments, decisions, outcomes=()):
        """Reject invalid edits and list pieces still missing from a partial design."""
        _plain(text)
        if not isinstance(treatments, dict) or not isinstance(decisions, list):
            raise ValueError("Supply treatments and an ordered list of decisions")
        if not isinstance(outcomes, (list, tuple)):
            raise ValueError("Supply an ordered list of simulation outcomes")
        if decisions and outcomes:
            raise ValueError(
                "Choose decisions or simulation outcomes. For a simulation with "
                "participant decisions, record those decisions in the supplied plan."
            )
        gaps = []
        if not treatments:
            gaps.append({"code": "MISSING_TREATMENT"})
        if not decisions and not outcomes:
            gaps.append({"code": "MISSING_DECISION"})
        available = set(treatments)
        used = set()
        for name, t in treatments.items():
            _identifier(name)
            _keys(t, ("description", "levels"))
            _plain(t["description"])
            levels = t["levels"]
            if (
                not isinstance(levels, (list, tuple))
                or len(levels) < 2
                or len({_number(v) for v in levels}) != len(levels)
            ):
                raise ValueError(f"Supply distinct numeric treatment levels for {name}")
        fields = {"name", "description", "parents"}
        if decisions:
            fields.update(("actor", "question", "observes", "options"))
        for d in decisions or outcomes:
            _keys(d, fields)
            name = d["name"]
            _identifier(name)
            _plain(d["description"])
            if name in available:
                raise ValueError(f"Repeated study variable {name}")
            parents = d["parents"]
            if decisions:
                _identifier(d["actor"])
                _plain(d["question"])
                visible = d["observes"]
                if (
                    not isinstance(visible, list)
                    or not all(isinstance(k, str) for k in visible)
                    or len(set(visible)) != len(visible)
                    or set(visible) - available
                ):
                    raise ValueError(
                        f"{name} must observe distinct treatments or earlier decisions"
                    )
                if not isinstance(parents, dict) or parents.keys() - set(visible):
                    raise ValueError(f"{name} lists an unobserved direct cause")
                options = d["options"]
                if not isinstance(options, dict) or len(options) < 2:
                    raise ValueError(f"Supply at least two options for {name}")
                for label in options:
                    _plain(label)
                if len({_number(v) for v in options.values()}) != len(options):
                    raise ValueError(f"{name} needs distinct numeric scores")
                used.update(visible)
            else:
                if not isinstance(parents, dict) or parents.keys() - available:
                    raise ValueError(
                        f"{name} needs treatments or earlier outcomes as parents"
                    )
                used.update(parents)
            if any(
                v not in ("positive", "negative", "unknown") for v in parents.values()
            ):
                raise ValueError(f"Invalid path direction for {name}")
            if not parents:
                kind = "decision" if decisions else "outcome"
                gaps.append({"code": "MISSING_PARENT", kind: name})
            available.add(name)
        for name in sorted(treatments.keys() - used):
            gaps.append({"code": "UNUSED_TREATMENT", "treatment": name})
        return gaps

    @property
    def scm(self):
        measures = self.outcomes or self.decisions
        descriptions = {k: t["description"] for k, t in self.treatments.items()}
        descriptions.update({d["name"]: d["description"] for d in measures})
        h = Hypothesis(
            self.text,
            vary={k: t["levels"] for k, t in self.treatments.items()},
            measure=[d["name"] for d in measures],
            descriptions=descriptions,
        )
        return h.scm({d["name"]: d["parents"] for d in measures})

    def bind(self, simulation):
        """Cross a simulation's parameters with the study grid, keeping its schedule."""
        self._validate()
        if not self.outcomes:
            raise ValueError(
                "Use simulation outcomes for bind, or design a decision study with a model"
            )
        return self.scm.design(simulation)

    @property
    def run_count(self):
        return math.prod(len(t["levels"]) for t in self.treatments.values())

    @property
    def decision_count(self):
        return self.run_count * len(self.decisions)

    def check_visibility(self, **expected):
        """Require the exact input set for every decision before building a plan."""
        actual = {d["name"]: set(d["observes"]) for d in self.decisions}
        if {k: set(v) for k, v in expected.items()} != actual:
            raise ValueError(f"Review participant information. Actual inputs {actual}")

    def to_dict(self):
        self._validate()
        return deepcopy(
            dict(
                type="causal_study",
                version=1,
                text=self.text,
                treatments=self.treatments,
                decisions=self.decisions,
                proposal=self.proposal,
                **({"outcomes": self.outcomes} if self.outcomes else {}),
            )
        )

    @classmethod
    def from_dict(cls, data):
        if data.get("type") != "causal_study" or data.get("version") != 1:
            raise ValueError("Expected a version 1 causal study")
        return cls(
            data["text"],
            data["treatments"],
            data["decisions"],
            data.get("proposal"),
            outcomes=data.get("outcomes", []),
        )

    def intervene(self, name, *, levels=None):
        """Assign a decision externally and retain the experiment needed downstream."""
        self._validate()
        decision = next((d for d in self.decisions if d["name"] == name), None)
        if decision is None:
            raise ValueError(f"Unknown decision {name}")
        # Follow the information graph forward to find affected decisions.
        affected = {name}
        for d in self.decisions:
            if affected.intersection(d["observes"]):
                affected.add(d["name"])
        if len(affected) == 1:
            raise ValueError(f"No later decision observes {name}")
        # Include the other inputs of those decisions, recursively. Cut only
        # the incoming edges of the assigned decision, preserving its units.
        needed = affected.copy()
        kept = []
        for d in reversed(self.decisions):
            if d["name"] in needed and d["name"] != name:
                kept.append(d)
                needed.update(d["observes"])
        treatments = {k: t for k, t in self.treatments.items() if k in needed}
        treatments[name] = dict(
            description=decision["description"],
            levels=(
                list(decision["options"].values()) if levels is None else list(levels)
            ),
        )
        return CausalStudy(
            self.text,
            treatments,
            list(reversed(kept)),
            proposal={"intervention": name, "source": self.to_dict()},
        )

    @staticmethod
    def decision_question(d, descriptions):
        """Build the same EDSL question for draft previews and execution."""
        from edsl import QuestionMultipleChoice

        # Keep the label and amount together for the deciding participant.
        # Only the selected numeric value is shared with later actors.
        menu = list(d["options"].values())
        legend = "\n".join(f"{v} = {label}" for label, v in d["options"].items())
        facts = [descriptions[k] + " = {{ " + k + " }}" for k in d["observes"]]
        return QuestionMultipleChoice(
            question_name=d["name"],
            question_text=d["question"]
            + "\n"
            + "\n".join(facts)
            + "\nSelect one numeric value.\n"
            + legend,
            question_options=menu,
            use_code=False,
            include_comment=False,
        )

    def design(self, model):
        """Lower to QuestionMultipleChoice, Ask, Call, View and Param bindings."""
        self._validate()
        if self.outcomes:
            raise ValueError(
                "Use bind(simulation) for a study with simulation outcomes"
            )
        scm = self.scm
        roles = {d["actor"] for d in self.decisions}
        if isinstance(model, dict) and model.keys() != roles:
            raise ValueError(f"Supply exactly one model per role {sorted(roles)}")
        bindings = {k: Param(k) for k in self.treatments}
        machines, schedule, record = {}, [], {}
        for d in self.decisions:
            actor, name = d["actor"], d["name"]
            if actor not in machines:
                machines[actor] = Machine("Role_" + actor, {}, {}, {}, {})
            m = machines[actor]
            q = self.decision_question(d, scm.hypothesis.descriptions)
            menu = list(d["options"].values())
            m.fields[name] = state_field(StateType.number(), 0)
            m.commands[name] = Command(
                {"action": StateType.choice(menu)}, (assign(name, arg("action")),)
            )
            m.view[name] = field(name)
            participant = model[actor] if isinstance(model, dict) else model
            schedule.append(
                Ask(
                    q.by(participant),
                    scenario={k: bindings[k] for k in d["observes"]},
                    then=Call(actor, name, {"action": q.answer}),
                )
            )
            record[name] = bindings[name] = View(actor, name)
        return Simulation(
            machines=machines,
            axes=scm.hypothesis.vary,
            schedule=schedule,
            record=record,
            max_rounds=1,
            history=False,
        )
