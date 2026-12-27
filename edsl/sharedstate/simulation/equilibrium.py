"""Finite best responses and simulated expectations for declarative plans."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, replace
import json
import math
import subprocess

from .plan import Simulation


@dataclass(frozen=True)
class BestResponse:
    """One role's payoff column and Cartesian product of policy choices.

    Scalar controls must affect only the named role. For a population, member
    selects the same index in the payoff vector and each policy vector.
    """

    name: str
    payoff: str
    choices: dict
    member: int | None = None


@dataclass(frozen=True)
class FixedPoint:
    """Move a float or float vector toward the mean of a recorded outcome."""

    parameter: str
    observation: str
    rate: float = 0.5


@dataclass(frozen=True)
class EmpiricalCDF(FixedPoint):
    """Estimate P(outcome < x) at nonnegative, equally spaced knots.

    Each group owns a contiguous row of knots. Optional group observations
    are zero-based and aligned with the observed sample. An optional second
    parameter receives the cumulative trapezoidal integrals of the rows.
    """

    points: int = 0
    step: float = 1.0
    group: str | None = None
    integral: str | None = None


@dataclass(frozen=True)
class Regret:
    """Stop on the largest mean unilateral gain and largest fixed-point residual."""

    tolerance: float = 1e-6
    residual_tolerance: float = 0.005
    max_iterations: int = 50


def _number(x):
    return (type(x) is float and math.isfinite(x)) or (
        type(x) is int and -(2**63) <= x < 2**63
    )


def _vector(value):
    return (
        isinstance(value, (tuple, list))
        and bool(value)
        and all(type(x) is float and math.isfinite(x) for x in value)
    )


@dataclass(frozen=True)
class Equilibrium:
    """Solve every environment independently using paired Rust trials.

    All strategies are compared at the same profile. Only the largest
    profitable response is applied. Repetitions set the number of training
    seeds and the size of a second, disjoint diagnostic sample.
    """

    simulation: Simulation
    strategies: tuple[BestResponse, ...] = ()
    updates: tuple[FixedPoint, ...] = ()
    convergence: Regret = Regret()
    report: tuple[str, ...] = ()

    def fit(self, data, *, parameters, moments, **kwargs):
        """Calibrate to empirical records and evaluate optional held-out observations."""
        from .calibration import calibrate

        return calibrate(self, data, parameters=parameters, moments=moments, **kwargs)

    def grid(self, **axes):
        return replace(self, simulation=self.simulation.grid(**axes))

    def validate(self):
        s, stop = self.simulation, self.convergence
        s.validate()
        if not self.strategies and not self.updates:
            raise ValueError("Specify at least one strategy or update")
        if (
            not isinstance(stop, Regret)
            or any(
                not _number(t) or t < 0
                for t in (stop.tolerance, stop.residual_tolerance)
            )
            or type(stop.max_iterations) is not int
            or not 1 <= stop.max_iterations < 2**63
        ):
            raise ValueError("Invalid convergence settings")
        if s.seed + 2 * s.repetitions > 2**63:
            raise ValueError("Insufficient seed range for held-out trials")
        params, outputs = s.parameters, s.outputs()
        if (
            not isinstance(self.report, (tuple, list))
            or not all(isinstance(k, str) and k in outputs for k in self.report)
            or len(set(self.report)) != len(self.report)
        ):
            raise ValueError("Report requires distinct recorded outputs")
        owners, names = set(), set()

        def claim(key, member=None):
            if not isinstance(key, str) or key not in params:
                raise ValueError(f"Unknown simulation parameter {key!r}")
            if (
                (key, None) in owners
                or (key, member) in owners
                or (member is None and any(k == key for k, _ in owners))
            ):
                raise ValueError(f"Overlapping parameter controls for {key}")
            owners.add((key, member))
            return params[key]

        def choices(key, values, member=None):
            default = claim(key, member)
            if member is not None:
                if not _vector(default) or member >= len(default):
                    raise ValueError(
                        f"Expected a policy vector containing member {member}"
                    )
                default = default[member]
            if (
                not isinstance(values, (tuple, list))
                or not values
                or not all(type(x) is type(default) and _number(x) for x in values)
                or len(set(values)) != len(values)
            ):
                raise ValueError(f"Expected distinct numeric choices matching {key}")
            return default

        for key, values in s.axes.items():
            choices(key, values)
        for role in self.strategies:
            if (
                not isinstance(role, BestResponse)
                or not isinstance(role.name, str)
                or not role.name
                or role.name in names
            ):
                raise ValueError("Expected distinct nonempty strategy names")
            names.add(role.name)
            if (
                not isinstance(role.payoff, str)
                or role.payoff not in outputs
                or not isinstance(role.choices, dict)
                or not role.choices
            ):
                raise ValueError(
                    f"Specify a recorded payoff and policy choices for {role.name}"
                )
            if role.member is not None and (
                type(role.member) is not int or role.member < 0
            ):
                raise ValueError("Invalid member index")
            for key, values in role.choices.items():
                if choices(key, values, role.member) not in values:
                    raise ValueError(f"Include initial value of {key} in choices")
        for b in self.updates:
            if (
                not isinstance(b, FixedPoint)
                or not isinstance(b.observation, str)
                or b.observation not in outputs
            ):
                raise ValueError("Updates require a recorded observation")
            if not _number(b.rate) or not 0 < b.rate <= 1:
                raise ValueError("Update rate must be in (0, 1]")
            initial = claim(b.parameter)
            if isinstance(b, EmpiricalCDF):
                if (
                    not _vector(initial)
                    or type(b.points) is not int
                    or b.points < 2
                    or len(initial) % b.points
                    or not _number(b.step)
                    or b.step <= 0
                ):
                    raise ValueError("Invalid CDF layout")
                if (
                    b.group is None
                    and len(initial) != b.points
                    or b.group is not None
                    and (not isinstance(b.group, str) or b.group not in outputs)
                ):
                    raise ValueError("Expected a recorded CDF group")
                for i, p in enumerate(initial):
                    if not 0 <= p <= 1 or (i % b.points and p < initial[i - 1]):
                        raise ValueError("Expected nondecreasing CDF probabilities")
                if b.integral is not None:
                    areas = claim(b.integral)
                    if not _vector(areas) or len(areas) != len(initial):
                        raise ValueError("Invalid CDF integral layout")
            elif not (
                _vector(initial) or type(initial) is float and math.isfinite(initial)
            ):
                raise ValueError("Mean updates require a float or float vector")
        return self

    def _settings(self):
        self.validate()
        return dict(
            strategies=[asdict(x) for x in self.strategies],
            updates=[asdict(x) for x in self.updates],
            report=list(self.report),
            convergence=asdict(self.convergence),
        )

    def to_dict(self):
        return dict(
            type="equilibrium",
            version=1,
            simulation=self.simulation.to_dict(),
            **self._settings(),
        )

    def to_json(self):
        return json.dumps(self.to_dict(), allow_nan=False)

    @classmethod
    def from_dict(cls, data):
        d = dict(data)
        if (
            d.pop("type", None) != "equilibrium"
            or type(d.get("version")) is not int
            or d.pop("version") != 1
        ):
            raise ValueError("Unsupported equilibrium format")
        return cls(
            simulation=Simulation.from_dict(d.pop("simulation")),
            strategies=tuple(BestResponse(**x) for x in d.pop("strategies")),
            updates=tuple(
                (EmpiricalCDF if "points" in x else FixedPoint)(**x)
                for x in d.pop("updates")
            ),
            report=tuple(d.pop("report")),
            convergence=Regret(**d.pop("convergence")),
            **d,
        ).validate()

    @classmethod
    def from_json(cls, text):
        return cls.from_dict(json.loads(text))

    def compile(self, target="rust", *, optimize=True):
        return EquilibriumCompiler(self, target, optimize)

    def solve(self, *, backend="rust", workers=None, optimize=True):
        return self.compile(backend, optimize=optimize).run(workers=workers)


@dataclass
class EquilibriumResults:
    """One solution per cell, plus convergence traces and paired deviations."""

    simulation: Simulation
    rows: dict

    def fitted(self, cell=0):
        """A fresh ordinary plan for the last evaluated profile, even on failure."""
        return replace(
            self.simulation,
            axes={},
            parameters=deepcopy(self.rows["solutions"][cell]["parameters"]),
        )

    def to_json(self):
        return json.dumps(self.rows, allow_nan=False)

    @property
    def solutions(self):
        from .runner import SimulationResults

        return SimulationResults._table(self.rows["solutions"])

    @property
    def iterations(self):
        from .runner import SimulationResults

        return SimulationResults._table(self.rows["iterations"])

    @property
    def responses(self):
        from .runner import SimulationResults

        return SimulationResults._table(self.rows["responses"])


class EquilibriumCompiler:
    def __init__(self, problem, target, optimize):
        problem = Equilibrium.from_json(problem.to_json())
        self._prepare(problem.simulation, problem._settings(), target, optimize)

    def _prepare(self, s, settings, target, optimize):
        from .compiler import _Project, _has_ask

        if target != "rust":
            raise ValueError("The simulation solver requires the Rust backend")
        self.simulation = s
        if _has_ask(s.setup) or _has_ask(s.schedule):
            raise ValueError(
                "Paired trials require a standalone simulation without Ask"
            )
        settings = dict(**settings, axes=s.axes, until=s.until is not None)
        # Only final observations enter the optimizer. Environment axes belong
        # to the outer solve, never to an individual best-response evaluation.
        plan = replace(s, axes={}, trace=False, history=False)
        self._project = _Project(plan, target, optimize, equilibrium=settings)
        self.is_typed = self._project.is_typed
        if optimize and not self.is_typed:
            raise ValueError(
                "Typed lowering unavailable. Use optimize=False for the general Rust scheduler"
            )

    def write(self, directory):
        return self._project.write(directory)

    def build(self, output=None, **kwargs):
        return self._project.build(output, **kwargs)

    def run(self, *, workers=None):
        return EquilibriumResults(self.simulation, self._run(workers))

    def _run(self, workers):
        if workers is not None and (
            type(workers) is not int or not 1 <= workers < 2**63
        ):
            raise ValueError("Expected a positive worker count")
        cmd = [self._project.binary or self.build()]
        if workers is not None:
            cmd += ["--workers", str(workers)]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(f"Simulation solver failed: {result.stderr.strip()}")
        return json.loads(result.stdout)
