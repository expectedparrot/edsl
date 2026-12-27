"""Declarative hypotheses, factorial experiments and recursive linear SCMs.

The experiment uses the existing simulation compiler. Estimation also accepts
external observations. Only the researcher can justify the causal assumptions.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from itertools import product
import json
import math

from .runner import SimulationResults


def _number(value):
    if not isinstance(value, (float, int)) or not math.isfinite(value):
        raise ValueError(f"Expected a finite numeric value, got {value!r}")
    return value


class _Serializable:
    def to_json(self):
        return json.dumps(self.to_dict(), allow_nan=False, indent=2)

    @classmethod
    def from_json(cls, text):
        return cls.from_dict(json.loads(text))


@dataclass(frozen=True)
class Hypothesis(_Serializable):
    """Numeric interventions and measurements, listed in causal order."""

    text: str
    vary: dict
    measure: tuple
    descriptions: dict = field(default_factory=dict)
    scores: dict = field(default_factory=dict)

    def __post_init__(self):
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("Supply a hypothesis")
        if (
            not isinstance(self.vary, dict)
            or not self.vary
            or not isinstance(self.measure, (tuple, list))
            or not self.measure
        ):
            raise ValueError(
                "Supply treatment axes and an ordered list of measurements"
            )
        names = [*self.vary, *self.measure]
        if any(
            not isinstance(k, str) or not k.isidentifier() or k == "intercept"
            for k in names
        ) or len(names) != len(set(names)):
            raise ValueError("Expected distinct variable names other than intercept")
        if (
            not isinstance(self.descriptions, dict)
            or self.descriptions.keys() - set(names)
            or not all(isinstance(v, str) for v in self.descriptions.values())
        ):
            raise ValueError("Descriptions must name declared variables")
        if not isinstance(self.scores, dict) or self.scores.keys() - self.vary.keys():
            raise ValueError("Scores must name a declared treatment")
        for k, levels in self.vary.items():
            if not isinstance(levels, (list, tuple)):
                raise ValueError(f"Expected a sequence of levels for {k}")
            if k in self.scores:
                scores = self.scores[k]
                if (
                    not isinstance(scores, dict)
                    or not all(isinstance(v, str) for v in levels)
                    or scores.keys() != set(levels)
                    or len(scores) != len(levels)
                ):
                    raise ValueError("Supply a numeric score for each distinct label")
                levels = list(scores.values())
            if len(levels) < 2 or len({_number(v) for v in levels}) != len(levels):
                raise ValueError(f"Supply distinct numeric treatment levels for {k}")
        object.__setattr__(self, "vary", {k: tuple(v) for k, v in self.vary.items()})
        object.__setattr__(self, "measure", tuple(self.measure))
        object.__setattr__(self, "descriptions", dict(self.descriptions))
        object.__setattr__(self, "scores", {k: dict(v) for k, v in self.scores.items()})

    def encode(self, name, value):
        if name in self.scores:
            if value not in self.scores[name]:
                raise ValueError(f"Unknown treatment level for {name}")
            return self.scores[name][value]
        return _number(value)

    def to_dict(self):
        return dict(
            type="hypothesis",
            version=1,
            text=self.text,
            vary={k: list(v) for k, v in self.vary.items()},
            measure=list(self.measure),
            descriptions=dict(self.descriptions),
            scores={k: dict(v) for k, v in self.scores.items()},
        )

    @classmethod
    def from_dict(cls, data):
        if data.get("type") != "hypothesis" or data.get("version") != 1:
            raise ValueError("Expected a version 1 hypothesis")
        return cls(
            data["text"],
            data["vary"],
            data["measure"],
            data["descriptions"],
            data["scores"],
        )

    def scm(self, paths=None):
        """By default estimate every treatment's effect on each outcome."""
        if paths is None:
            paths = {y: dict.fromkeys(self.vary, "unknown") for y in self.measure}
        return SCM(self, paths)

    def propose(self, model, *, cache=False):
        """Classify each candidate path with a constrained EDSL question."""
        from edsl import QuestionMultipleChoice
        from .decisions import Decisions, decision_spec

        candidates = [
            (x, y)
            for i, y in enumerate(self.measure)
            for x in (*self.vary, *self.measure[:i])
        ]
        options = ["positive", "negative", "unknown", "omit"]
        text = (
            "Translate this research hypothesis into direct causal paths. "
            "Hypothesis [{{ hypothesis }}]. Variable definitions [{{ definitions }}]. "
            "Manipulated variables and levels [{{ treatments }}]. Label scores [{{ scores }}]. "
            "For each candidate choose positive or negative if a direction is hypothesized, "
            "unknown for an included path without a sign, or omit for an absent direct path. "
            "Include at least one direct cause per measured outcome. Do not estimate any effects."
        )
        question = QuestionMultipleChoice(
            question_name="path_sign",
            question_text=text
            + " Evaluate only the direct path {{ cause }} to {{ outcome }}. "
            "All measured variables in causal order are {{ outcomes }}.",
            question_options=options,
            include_comment=False,
            use_code=False,
        )
        spec = decision_spec(question.by(model))
        paths = {y: {} for y in self.measure}
        answers = []
        with Decisions(cache=cache) as decisions:
            for x, y in candidates:
                scenario = dict(
                    hypothesis=self.text,
                    definitions=self.descriptions,
                    treatments=self.to_dict()["vary"],
                    scores=self.scores,
                    outcomes=list(self.measure),
                    cause=x,
                    outcome=y,
                )
                sign = decisions._infer(spec, scenario)
                answers.append(dict(cause=x, outcome=y, answer=sign))
                if sign != "omit":
                    paths[y][x] = sign
        return SCM(self, paths, proposal=dict(job=spec, answers=answers))


@dataclass(frozen=True)
class SCM(_Serializable):
    """One additive equation per measurement. Signs are predictions, never constraints."""

    hypothesis: Hypothesis
    paths: dict
    proposal: dict | None = None

    def __post_init__(self):
        h = self.hypothesis
        if not isinstance(self.paths, dict) or self.paths.keys() != set(h.measure):
            raise ValueError("Supply exactly one equation per measurement")
        available = set(h.vary)
        for y in h.measure:
            parents = self.paths[y]
            if (
                not isinstance(parents, dict)
                or not parents
                or parents.keys() - available
            ):
                raise ValueError(
                    f"{y} needs parents from treatments or earlier measurements"
                )
            if any(
                v not in ("unknown", "positive", "negative") for v in parents.values()
            ):
                raise ValueError("Invalid path direction")
            available.add(y)
        object.__setattr__(self, "paths", {y: dict(self.paths[y]) for y in h.measure})

    def to_dict(self):
        return dict(
            type="scm",
            version=1,
            hypothesis=self.hypothesis.to_dict(),
            paths={y: dict(p) for y, p in self.paths.items()},
            proposal=deepcopy(self.proposal),
        )

    @classmethod
    def from_dict(cls, data):
        if data.get("type") != "scm" or data.get("version") != 1:
            raise ValueError("Expected a version 1 SCM")
        return cls(
            Hypothesis.from_dict(data["hypothesis"]),
            data["paths"],
            data.get("proposal"),
        )

    def to_dot(self):
        """Return a Graphviz graph for review before execution."""
        lines = ["digraph hypothesis {", "  rankdir=LR;"]
        for k in self.hypothesis.vary:
            lines.append(f'  "{k}" [shape=box];')
        for y, parents in self.paths.items():
            for x, sign in parents.items():
                lines.append(f'  "{x}" -> "{y}" [label="{sign}"];')
        return "\n".join([*lines, "}"])

    def design(self, simulation):
        """Bind causes to Param names and outcomes to explicit result columns."""
        vary = self.hypothesis.vary
        unknown = vary.keys() - simulation.parameters.keys() - simulation.axes.keys()
        outputs = simulation.outputs()
        missing = self.paths.keys() - outputs.keys()
        extra = simulation.axes.keys() - vary.keys()
        if unknown or missing or extra:
            raise ValueError(
                f"Unbound treatments {sorted(unknown)}, missing outcomes {sorted(missing)}, extra grid axes {sorted(extra)}"
            )
        for name in self.paths:
            if outputs[name].op == "views":
                raise ValueError(
                    f"{name} is a population column. Record a numeric summary per run."
                )
        return simulation.grid(**vary)

    def fit(self, observations, *, allow_partial=False):
        """Fit records or a complete simulation grid.

        With allow_partial=True, report rank-deficient equations separately
        and retain identifiable equations. Invalid input data still raise.
        """
        from edsl.dataset import Dataset
        from .causal_fit import estimate

        if isinstance(observations, Dataset):
            observations = observations.to_dicts(remove_prefix=False)
        if not isinstance(observations, SimulationResults):
            return estimate(self, list(observations), allow_partial=allow_partial)
        rows, seeds = self._grid(observations)
        return estimate(
            self,
            rows,
            clusters=seeds if len(set(seeds)) > 1 else None,
            allow_partial=allow_partial,
        )

    def compare(self, runs, *, treatment, baseline=None, tolerance=0, history=False):
        """Compare each treatment level to the baseline within matched seeds.

        Pass a mapping of model labels to SimulationResults. The first model
        is the reference for differences in changes. Other axes stay fixed.
        These are total changes, including any paths through other outcomes.
        Set history=True to include the measured outcomes at every round.
        """
        from .causal_comparison import CausalComparison

        return CausalComparison.build(
            self, runs, treatment, baseline, tolerance, history
        )

    def _grid(self, observations):
        """Validate the full factorial design before fitting or pairing runs."""
        h = self.hypothesis
        rows = []
        seeds = []
        cells = {}
        for run in observations.rows["runs"]:
            if type(run.get("seed")) is not int or run["seed"] < 0:
                raise ValueError("Expected a nonnegative integer trial seed")
            if run["rejections"]:
                raise ValueError("Rejected commands in simulation results")
            if (
                any("param." + k not in run for k in h.vary)
                or self.paths.keys() - run.keys()
            ):
                raise ValueError("Missing simulation treatment or outcome")
            causes = {k: run["param." + k] for k in h.vary}
            cell = tuple(causes.values())
            seen = cells.setdefault(cell, set())
            if run["seed"] in seen:
                raise ValueError("Duplicate cell and seed")
            seen.add(run["seed"])
            seeds.append(run["seed"])
            rows.append({**causes, **{y: run[y] for y in h.measure}})
        unique = set(seeds)
        if len(cells) != math.prod(map(len, h.vary.values())) or any(
            cells.get(cell) != unique for cell in product(*h.vary.values())
        ):
            raise ValueError("Expected a complete treatment grid with matching seeds")
        return rows, seeds
