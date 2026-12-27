"""Generalized and simulated method of moments for standalone EDSL plans."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, replace
import json
import math

from .equilibrium import Equilibrium, EquilibriumCompiler, Regret, _number
from .plan import Simulation
from .runner import SimulationResults


@dataclass(frozen=True)
class Moment:
    """Mean of (output - target) times an optional recorded instrument.

    A scalar output contributes one observation per repetition. A vector
    contributes one per element, or just the element selected by index.
    A vector target is aligned within each repetition.
    """

    output: str
    target: float | list[float] = 0.0
    instrument: str | None = None
    index: int | None = None


@dataclass(frozen=True)
class GMM:
    """Estimate bounded scalar parameters using common simulation seeds.

    Initial values come from the plan. The first step uses identity weights
    unless weights is a symmetric positive definite matrix. A second step
    uses the inverse centered covariance of the first step contributions.
    """

    model: Simulation | Equilibrium
    bounds: dict[str, tuple[float, float]]
    moments: tuple[Moment, ...]
    weights: list[list[float]] | None = None
    two_step: bool = False
    ridge: float = 0.0
    tolerance: float = 1e-7
    max_iterations: int = 100

    @property
    def simulation(self):
        return (
            self.model.simulation if isinstance(self.model, Equilibrium) else self.model
        )

    def validate(self):
        if not isinstance(self.model, (Simulation, Equilibrium)):
            raise ValueError("Expected a Simulation or Equilibrium")
        self.model.validate()
        s = self.simulation
        if s.axes:
            raise ValueError(
                "Fit one design at a time. Put observations in a population or repetitions"
            )
        if s.seed + 2 * s.repetitions > 2**63:
            raise ValueError("Insufficient seed range for validation")
        claimed = set()
        if isinstance(self.model, Equilibrium):
            for role in self.model.strategies:
                claimed.update(role.choices)
            for update in self.model.updates:
                claimed.add(update.parameter)
                claimed.add(getattr(update, "integral", None))
        if not isinstance(self.bounds, dict) or not self.bounds:
            raise ValueError("Specify bounds for at least one parameter")
        for name, pair in self.bounds.items():
            x = s.parameters.get(name)
            if (
                name in claimed
                or type(x) is not float
                or not isinstance(pair, (tuple, list))
                or len(pair) != 2
                or not all(map(_number, pair))
                or not pair[0] <= x <= pair[1]
                or not 0 < float(pair[1]) - float(pair[0]) < math.inf
            ):
                raise ValueError(
                    f"Expected an uncontrolled float parameter inside finite, increasing bounds for {name}"
                )
        if not isinstance(self.moments, (tuple, list)) or len(self.moments) < len(
            self.bounds
        ):
            raise ValueError("Supply at least as many moments as parameters")
        outputs = s.outputs()
        for m in self.moments:
            if (
                not isinstance(m, Moment)
                or not isinstance(m.output, str)
                or m.output not in outputs
            ):
                raise ValueError("Moment requires a recorded output")
            if m.instrument is not None and (
                not isinstance(m.instrument, str) or m.instrument not in outputs
            ):
                raise ValueError("Unknown moment instrument")
            if m.index is not None and (
                type(m.index) is not int or not 0 <= m.index < 2**63
            ):
                raise ValueError("Invalid moment index")
            if not _number(m.target) and not (
                isinstance(m.target, (tuple, list))
                and m.target
                and m.index is None
                and all(map(_number, m.target))
            ):
                raise ValueError("Expected finite moment targets")
        if self.weights is not None:
            n = len(self.moments)
            w = self.weights
            if (
                not isinstance(w, (tuple, list))
                or len(w) != n
                or not all(
                    isinstance(row, (tuple, list))
                    and len(row) == n
                    and all(map(_number, row))
                    for row in w
                )
                or any(w[i][j] != w[j][i] for i in range(n) for j in range(i))
            ):
                raise ValueError(
                    "Expected a symmetric square weight matrix matching the moments"
                )
        if (
            type(self.two_step) is not bool
            or not _number(self.ridge)
            or self.ridge < 0
            or (self.ridge and not self.two_step)
        ):
            raise ValueError("Only two-step GMM accepts a nonnegative covariance ridge")
        if (
            not _number(self.tolerance)
            or not 0 < self.tolerance < 1
            or type(self.max_iterations) is not int
            or not 1 <= self.max_iterations < 2**63
        ):
            raise ValueError("Invalid optimizer settings")
        return self

    def _settings(self):
        self.validate()
        return dict(
            bounds=self.bounds,
            moments=[asdict(m) for m in self.moments],
            weights=self.weights,
            two_step=self.two_step,
            ridge=self.ridge,
            tolerance=self.tolerance,
            max_iterations=self.max_iterations,
        )

    def to_dict(self):
        return dict(
            type="gmm", version=1, model=self.model.to_dict(), **self._settings()
        )

    def to_json(self):
        return json.dumps(self.to_dict(), allow_nan=False)

    @classmethod
    def from_dict(cls, data):
        d = dict(data)
        if (
            d.pop("type", None) != "gmm"
            or type(d.get("version")) is not int
            or d.pop("version") != 1
        ):
            raise ValueError("Unsupported GMM format")
        model = d.pop("model")
        loader = Equilibrium if model.get("type") == "equilibrium" else Simulation
        return cls(
            model=loader.from_dict(model),
            moments=tuple(Moment(**m) for m in d.pop("moments")),
            **d,
        ).validate()

    @classmethod
    def from_json(cls, text):
        return cls.from_dict(json.loads(text))

    def compile(self, target="rust", *, optimize=True):
        return GMMCompiler(self, target, optimize)

    def fit(self, *, backend="rust", workers=None, optimize=True):
        return self.compile(backend, optimize=optimize).run(workers=workers)


@dataclass
class GMMResults:
    """Diagnostics and the original problem, with a reusable fitted model."""

    problem: GMM
    rows: dict

    @property
    def estimates(self):
        return self.rows["estimates"]

    @property
    def iterations(self):
        return SimulationResults._table(self.rows["iterations"])

    @property
    def moments(self):
        return SimulationResults._table(self.rows["moments"])

    def fitted(self):
        s = self.problem.simulation
        fitted = replace(s, parameters={**deepcopy(s.parameters), **self.estimates})
        if isinstance(self.problem.model, Equilibrium):
            return replace(self.problem.model, simulation=fitted)
        return fitted

    def to_json(self):
        return json.dumps(self.rows, allow_nan=False)


class GMMCompiler(EquilibriumCompiler):
    def __init__(self, problem, target, optimize):
        self.problem = GMM.from_json(problem.to_json())
        s = self.problem.simulation
        settings = (
            self.problem.model._settings()
            if isinstance(self.problem.model, Equilibrium)
            else dict(
                strategies=[], updates=[], report=[], convergence=asdict(Regret())
            )
        )
        settings["estimation"] = self.problem._settings()
        self._prepare(s, settings, target, optimize)

    def run(self, *, workers=None):
        return GMMResults(self.problem, self._run(workers))
