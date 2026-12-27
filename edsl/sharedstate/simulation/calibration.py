"""Bind observed data to simulation inputs and targets, then score a fitted plan."""

from __future__ import annotations

import csv
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
import hashlib
import json
import math
from pathlib import Path
from statistics import fmean, pvariance

from .equilibrium import Equilibrium
from .moments import GMM, GMMResults, Moment
from .plan import Population, Simulation
from .runner import SimulationResults


@dataclass(frozen=True)
class ObservedMoment:
    """Match a simulation output to a data column or a summary of that column.

    The statistic describes the observed side. The machine records the
    corresponding statistic on the simulation side.
    """

    output: str
    column: str
    statistic: str = "mean"
    instrument: str | None = None


def _records(data):
    from edsl.dataset import Dataset

    if isinstance(data, (str, Path)):
        with Path(data).open(newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            fields = reader.fieldnames or []
            if not all(fields) or len(set(fields)) != len(fields):
                raise ValueError("Expected distinct nonempty CSV column names")
            data = list(reader)
    elif isinstance(data, Dataset):
        data = data.to_dicts(remove_prefix=False)
    elif hasattr(data, "to_dict") and hasattr(data, "columns"):
        data = data.to_dict(orient="records")
    if isinstance(data, Mapping) or not hasattr(data, "__iter__"):
        raise ValueError("Expected nonempty tabular observations")
    rows = list(data)
    if not rows or not all(
        isinstance(row, Mapping) and None not in row for row in rows
    ):
        raise ValueError("Expected nonempty tabular observations")
    return [dict(row) for row in rows]


def _value(row, key):
    v = row.get(key)
    if (
        v is None
        or (isinstance(v, str) and not v.strip())
        or (isinstance(v, float) and not math.isfinite(v))
    ):
        raise ValueError(f"Missing or nonfinite value in {key!r}")
    return v


def _number(row, key):
    try:
        x = float(_value(row, key))
        if math.isfinite(x):
            return x
    except (TypeError, ValueError, OverflowError):
        pass
    raise ValueError(f"Expected a finite numeric observation in {key!r}")


def _split(data, holdout, key, seed):
    train = _records(data)
    test = []
    if type(holdout) is float:
        if not 0 < holdout < 1 or type(seed) is not int:
            raise ValueError(
                "Use a fraction strictly between zero and one and an integer split seed"
            )
        n = round(len(train) * holdout)
        if not 0 < n < len(train):
            raise ValueError("Need observations in both training and holdout")

        # Hash IDs to make membership independent of input file order.
        def rank(i):
            label = _value(train[i], key) if key else i
            return hashlib.sha256(f"{seed}:{label}".encode()).digest()

        reserved = set(sorted(range(len(train)), key=rank)[:n])
        test = [r for i, r in enumerate(train) if i in reserved]
        train = [r for i, r in enumerate(train) if i not in reserved]
    elif holdout is not None:
        test = _records(holdout)
    if key:
        ids = [str(_value(r, key)) for r in train + test]
        if len(set(ids)) != len(ids):
            raise ValueError(
                "Observation IDs must be unique across training and holdout"
            )
    return train, test


def _specs(spec):
    if isinstance(spec, (str, ObservedMoment)):
        spec = (spec,)
    if isinstance(spec, Mapping):
        spec = [ObservedMoment(k, v) for k, v in spec.items()]
    return tuple(ObservedMoment(x, x) if isinstance(x, str) else x for x in spec)


def _simulation(model):
    return model.simulation if isinstance(model, Equilibrium) else model


def _bind(model, rows, population, inputs):
    if population is None:
        return model
    s = _simulation(model)
    group = s.machines.get(population)
    if not isinstance(group, Population):
        raise ValueError("Expected a named simulation population")
    # Project explicitly. Neither the label nor unrelated columns are passed
    # into a person's decision just because they exist in the same record.
    template = group.members[0] if group.members else {}

    def convert(r, k, col):
        initial = template.get(k)
        if type(initial) in (float, int):
            x = _number(r, col)
            if type(initial) is int:
                if not x.is_integer():
                    raise ValueError(f"Expected an integer in {col!r}")
                return int(x)
            return x
        return _value(r, col)

    members = [{k: convert(r, k, col) for k, col in inputs.items()} for r in rows]
    bound = replace(
        s,
        machines={**s.machines, population: Population(group.machine, members=members)},
    )
    return replace(model, simulation=bound) if isinstance(model, Equilibrium) else bound


def _target(spec, rows, paired):
    values = [_number(row, spec.column) for row in rows]
    if paired:
        return values
    if spec.statistic == "mean":
        return fmean(values)
    if spec.statistic == "second_moment":
        return fmean(x * x for x in values)
    if spec.statistic == "variance":
        return pvariance(values)
    raise ValueError(f"Unknown observed statistic {spec.statistic!r}")


def _predict(model, outputs, workers, optimize):
    if isinstance(model, Equilibrium):
        result = replace(model, report=tuple(outputs)).solve(
            workers=workers, optimize=optimize
        )
        row = result.rows["solutions"][0]
        if not row["converged"]:
            raise RuntimeError(f"Prediction equilibrium failed with {row['status']}")
        return row["report"]
    runs = (
        replace(model, history=False, trace=False)
        .run(backend="rust", workers=workers, optimize=optimize)
        .rows["runs"]
    )
    if any(
        r["rejections"] or (model.until is not None and r["stop_reason"] != "until")
        for r in runs
    ):
        raise RuntimeError(
            "A prediction trial rejected a command or missed its stopping condition"
        )
    return {out: [r[out] for r in runs] for out in outputs}


def _summary(out, split, used, observed, predicted, n, group=None, baseline=None):
    actual, estimate = fmean(observed), fmean(predicted)

    def rmse(values):
        return math.sqrt(
            fmean((p - y) ** 2 for p, y in zip(values, observed, strict=True))
        )

    return dict(
        output=out,
        split=split,
        used=used,
        group=group,
        n=n,
        observed=actual,
        predicted=estimate,
        gap=estimate - actual,
        rmse=rmse(predicted) if baseline is not None else None,
        baseline_rmse=rmse([baseline] * n) if baseline is not None else None,
    )


@dataclass
class CalibrationResults:
    """Fitted estimator, comparison tables and observation-level residuals."""

    estimation: GMMResults
    rows: dict

    @property
    def estimates(self):
        return self.estimation.estimates

    def fitted(self, data=None):
        model = self.estimation.fitted()
        if data is None:
            return model
        if self.rows["population"] is None:
            raise ValueError("New input rows require a population")
        return _bind(
            model, _records(data), self.rows["population"], self.rows["inputs"]
        )

    @property
    def summary(self):
        return SimulationResults._table(self.rows["summary"])

    @property
    def residuals(self):
        return SimulationResults._table(self.rows["residuals"])

    @property
    def sensitivity(self):
        return SimulationResults._table(self.rows["sensitivity"])

    def to_json(self):
        return json.dumps(
            dict(
                type="calibration_results",
                version=1,
                problem=self.estimation.problem.to_dict(),
                estimation=self.estimation.rows,
                diagnostics=self.rows,
            ),
            allow_nan=False,
        )

    @classmethod
    def from_json(cls, text):
        d = json.loads(text)
        if d.get("type") != "calibration_results" or d.get("version") != 1:
            raise ValueError("Unsupported calibration results format")
        return cls(
            GMMResults(GMM.from_dict(d["problem"]), d["estimation"]), d["diagnostics"]
        )

    def choice_scores(self, outputs):
        """Multiclass Brier score against a constant training-share baseline."""
        names = tuple(outputs)
        available = {r["output"] for r in self.rows["residuals"]}
        if (
            len(names) < 2
            or len(set(names)) != len(names)
            or not set(names) <= available
        ):
            raise ValueError("Choose distinct recorded probability columns")
        trials = {}
        for r in self.rows["residuals"]:
            if r["output"] in names:
                trials.setdefault((r["split"], r["id"]), []).append(r)
        for rows in trials.values():
            if (
                len(rows) != len(names)
                or any(
                    r["observed"] not in (0.0, 1.0) or not 0 <= r["predicted"] <= 1
                    for r in rows
                )
                or sum(r["observed"] for r in rows) != 1
                or not math.isclose(
                    math.fsum(r["predicted"] for r in rows), 1.0, abs_tol=1e-8
                )
            ):
                raise ValueError(
                    "Expected one chosen alternative and probabilities summing to one per row"
                )
        cells = {}
        for row in self.rows["summary"]:
            if row["output"] in names:
                cells.setdefault((row["split"], row["group"]), []).append(row)
        scores = []
        for (split, group), rows in cells.items():
            model = math.fsum(r["rmse"] ** 2 for r in rows)
            baseline = math.fsum(r["baseline_rmse"] ** 2 for r in rows)
            scores.append(
                dict(
                    split=split,
                    group=group,
                    n=rows[0]["n"],
                    model=model,
                    baseline=baseline,
                    improvement=1 - model / baseline if baseline else None,
                )
            )
        return scores

    def report(
        self,
        path,
        *,
        title="Simulation calibration",
        description="",
        percentages=(),
        choices=(),
        labels=None,
    ):
        from .calibration_report import render

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            render(self, title, description, percentages, labels or {}, choices),
            encoding="utf-8",
        )
        return path


@dataclass(frozen=True)
class CalibrationPlan:
    """Reusable model and data bindings. Splits and input rows belong to the run."""

    model: Simulation | Equilibrium
    parameters: dict
    moments: tuple[ObservedMoment, ...] | dict
    checks: tuple[ObservedMoment, ...] | dict = ()
    population: str | None = None
    inputs: dict = field(default_factory=dict)
    weights: list | None = None
    two_step: bool = False
    ridge: float = 0.0
    tolerance: float = 1e-7
    max_iterations: int = 100

    def __post_init__(self):
        object.__setattr__(self, "moments", _specs(self.moments))
        object.__setattr__(self, "checks", _specs(self.checks))
        if not isinstance(self.model, (Simulation, Equilibrium)):
            raise ValueError("Expected a Simulation or Equilibrium")
        _validate_bindings(
            _simulation(self.model),
            self.population,
            self.inputs,
            self.moments,
            self.checks,
        )
        # Check parameter ownership, instruments and weighting dimensions before
        # fitting any folds. Actual targets are bound only from the training rows.
        GMM(
            self.model,
            self.parameters,
            tuple(Moment(x.output, instrument=x.instrument) for x in self.moments),
            **self._settings(),
        ).validate()

    def _settings(self):
        return dict(
            weights=self.weights,
            two_step=self.two_step,
            ridge=self.ridge,
            tolerance=self.tolerance,
            max_iterations=self.max_iterations,
        )

    def fit(
        self,
        data,
        *,
        key=None,
        holdout=None,
        split_seed=0,
        group_by=None,
        workers=None,
        optimize=True,
    ):
        return calibrate(
            self.model,
            data,
            parameters=self.parameters,
            moments=self.moments,
            checks=self.checks,
            population=self.population,
            inputs=self.inputs,
            key=key,
            holdout=holdout,
            split_seed=split_seed,
            group_by=group_by,
            workers=workers,
            optimize=optimize,
            **self._settings(),
        )

    def to_dict(self):
        return dict(
            type="calibration_plan",
            version=1,
            model=self.model.to_dict(),
            parameters=self.parameters,
            moments=[asdict(x) for x in self.moments],
            checks=[asdict(x) for x in self.checks],
            population=self.population,
            inputs=self.inputs,
            **self._settings(),
        )

    def to_json(self):
        return json.dumps(self.to_dict(), allow_nan=False)

    @classmethod
    def from_dict(cls, data):
        d = dict(data)
        if d.pop("type", None) != "calibration_plan" or d.pop("version", None) != 1:
            raise ValueError("Unsupported calibration plan")
        model = d.pop("model")
        loader = Equilibrium if model.get("type") == "equilibrium" else Simulation
        return cls(
            model=loader.from_dict(model),
            moments=tuple(ObservedMoment(**x) for x in d.pop("moments")),
            checks=tuple(ObservedMoment(**x) for x in d.pop("checks")),
            **d,
        )

    @classmethod
    def from_json(cls, text):
        return cls.from_dict(json.loads(text))


def _validate_bindings(s, population, inputs, targets, extra):
    paired = population is not None
    if paired and (
        not isinstance(population, str)
        or not isinstance(s.machines.get(population), Population)
    ):
        raise ValueError("Expected a named simulation population")
    if not paired and inputs:
        raise ValueError("Population inputs require a population")
    if not isinstance(inputs, Mapping) or not all(
        isinstance(x, str) and x for x in (*inputs, *inputs.values())
    ):
        raise ValueError("Map member attributes to column names")
    specs = targets + extra
    outputs = []
    for spec in specs:
        if (
            not isinstance(spec, ObservedMoment)
            or not isinstance(spec.output, str)
            or spec.output not in s.outputs()
            or not isinstance(spec.column, str)
        ):
            raise ValueError("Expected recorded outputs mapped to observed columns")
        if spec.output in outputs:
            raise ValueError(f"Duplicate calibration output {spec.output!r}")
        if spec.column in inputs.values():
            raise ValueError(f"Outcome {spec.column!r} also supplied as a member input")
        if spec.statistic not in ("mean", "second_moment", "variance"):
            raise ValueError(f"Unknown observed statistic {spec.statistic!r}")
        if paired and spec.statistic != "mean":
            raise ValueError("Population targets require individual observations")
        if spec in extra and spec.instrument is not None:
            raise ValueError("Instruments apply to estimation moments only")
        outputs.append(spec.output)
    return outputs


def calibrate(
    model,
    data,
    *,
    parameters,
    moments,
    checks=(),
    population=None,
    inputs=None,
    key=None,
    holdout=None,
    split_seed=0,
    group_by=None,
    workers=None,
    optimize=True,
    **settings,
):
    """Estimate on training records only and score the same parameters on held-out data.

    With a population, inputs maps member attributes to columns, and each
    recorded vector must align with observations. Otherwise each scalar
    simulation outcome is matched to a summary of the observed column.
    """
    s = _simulation(model)
    if any(
        x is not None and (not isinstance(x, str) or not x)
        for x in (key, group_by, population)
    ):
        raise ValueError("Expected nonempty column and population names")
    train, test = _split(data, holdout, key, split_seed)
    paired = population is not None
    if not paired and (inputs or group_by):
        raise ValueError(
            "Population inputs and subgroup diagnostics require a population"
        )
    if inputs is None:
        inputs = {}
    targets, extra = _specs(moments), _specs(checks)
    specs = targets + extra
    outputs = _validate_bindings(s, population, inputs, targets, extra)
    panels = []
    for name, rows in (("training", train), ("holdout", test)):
        if not rows:
            continue
        bound = _bind(model, rows, population, inputs)
        values = {x.output: _target(x, rows, paired) for x in specs}
        groups = [str(_value(r, group_by)) for r in rows] if group_by else []
        panels.append((name, rows, bound, values, groups))
    training = panels[0]
    problem = GMM(
        training[2],
        parameters,
        tuple(Moment(x.output, training[3][x.output], x.instrument) for x in targets),
        **settings,
    )
    fit = problem.fit(workers=workers, optimize=optimize)
    # Replications reuse the same empirical labels. The independent-row
    # sandwich would incorrectly count each copy as a new observation.
    if paired and s.repetitions > 1:
        fit.rows.update(standard_errors=None, covariance=None)
    result = dict(
        population=population,
        inputs=dict(inputs),
        key=key,
        group_by=group_by,
        targets=[asdict(x) for x in targets],
        checks=[asdict(x) for x in extra],
        counts={"training": len(train), "holdout": len(test)},
        summary=[],
        residuals=[],
        sensitivity=[],
    )
    for i, spec in enumerate(targets):
        for name, derivative in zip(
            fit.rows["parameter_order"], fit.rows["jacobian"][i], strict=True
        ):
            lo, hi = parameters[name]
            result["sensitivity"].append(
                dict(
                    output=spec.output,
                    parameter=name,
                    derivative=derivative,
                    change=derivative * (hi - lo) * 0.01,
                )
            )
    cached_predictions = None
    for split, rows, bound, values, groups in panels:
        sim = _simulation(bound)
        sim = replace(sim, parameters={**sim.parameters, **fit.estimates})
        fitted = (
            replace(bound, simulation=sim) if isinstance(bound, Equilibrium) else sim
        )
        if paired or cached_predictions is None:
            cached_predictions = _predict(fitted, outputs, workers, optimize)
        predictions = cached_predictions
        n = len(rows)
        for spec in specs:
            out = spec.output
            pred = predictions[out]
            used = spec in targets
            if not paired:
                if not all(type(x) in (int, float) and math.isfinite(x) for x in pred):
                    raise ValueError(f"Expected scalar predictions for {out}")
                result["summary"].append(
                    _summary(out, split, used, [values[out]], pred, n)
                )
                continue
            if not all(
                isinstance(v, list)
                and len(v) == n
                and all(type(x) in (int, float) and math.isfinite(x) for x in v)
                for v in pred
            ):
                raise ValueError(
                    f"Expected one finite prediction per observation for {out}"
                )
            y = values[out]
            p = [fmean(col) for col in zip(*pred, strict=True)]
            baseline = fmean(training[3][out])
            result["summary"].append(
                _summary(out, split, used, y, p, n, baseline=baseline)
            )
            for group in sorted(set(groups)):
                ids = [i for i, g in enumerate(groups) if g == group]
                result["summary"].append(
                    _summary(
                        out,
                        split,
                        used,
                        [y[i] for i in ids],
                        [p[i] for i in ids],
                        len(ids),
                        group,
                        baseline,
                    )
                )
            for i, row in enumerate(rows):
                result["residuals"].append(
                    dict(
                        split=split,
                        id=str(row[key]) if key else i,
                        group=groups[i] if groups else None,
                        output=out,
                        observed=y[i],
                        predicted=p[i],
                        gap=p[i] - y[i],
                    )
                )
    return CalibrationResults(fit, result)
