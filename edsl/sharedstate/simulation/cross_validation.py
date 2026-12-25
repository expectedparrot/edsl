"""Shared folds and out-of-sample comparisons for empirical simulation plans."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path

from .calibration import CalibrationPlan, _records, _value
from .runner import SimulationResults


@dataclass(frozen=True)
class CrossValidation:
    """Refit each candidate on the same training folds and pool held-out errors.

    Choose one output for RMSE or a set of mutually exclusive choices for
    the multiclass Brier score. The key identifies rows. A block identifies
    rows that must always be held out together.
    """

    candidates: dict[str, CalibrationPlan]
    key: str
    folds: int = 5
    seed: int = 0
    block_by: str | None = None
    group_by: str | None = None
    score: str | None = None
    choices: tuple[str, ...] = ()

    def __post_init__(self):
        if (
            not isinstance(self.candidates, dict)
            or not self.candidates
            or not all(
                isinstance(k, str) and k.strip() and isinstance(v, CalibrationPlan)
                for k, v in self.candidates.items()
            )
        ):
            raise ValueError("Supply named calibration plans")
        if type(self.folds) is not int or self.folds < 2 or type(self.seed) is not int:
            raise ValueError("Use at least two folds and an integer seed")
        if (
            not isinstance(self.key, str)
            or not self.key
            or any(
                k is not None and (not isinstance(k, str) or not k)
                for k in (self.block_by, self.group_by, self.score)
            )
        ):
            raise ValueError("Specify nonempty column names")
        if not isinstance(self.choices, (list, tuple)) or bool(self.score) == bool(
            self.choices
        ):
            raise ValueError("Specify either score or choices")
        if self.choices and (
            len(self.choices) < 2
            or not all(isinstance(k, str) and k for k in self.choices)
            or len(set(self.choices)) != len(self.choices)
        ):
            raise ValueError("Specify distinct choice outputs")
        object.__setattr__(self, "choices", tuple(self.choices))
        reference = None
        for name, candidate in self.candidates.items():
            paired = candidate.population is not None
            if not paired and (self.group_by or self.choices):
                raise ValueError(
                    "Subgroups and choice scores require population predictions"
                )
            bindings = {
                x.output: (x.column, x.statistic)
                for x in (*candidate.moments, *candidate.checks)
            }
            try:
                labels = tuple(bindings[k] for k in self.choices or (self.score,))
            except KeyError as e:
                raise ValueError(
                    f"{name} is missing scored output {e.args[0]!r}"
                ) from e
            if self.choices and len(set(labels)) != len(labels):
                raise ValueError("Choice outputs require distinct observed columns")
            if reference is None:
                reference = paired, labels
            elif reference != (paired, labels):
                raise ValueError(
                    "Compare the same observations, data columns and statistics"
                )

    def to_dict(self):
        return dict(
            type="cross_validation",
            version=1,
            key=self.key,
            folds=self.folds,
            seed=self.seed,
            block_by=self.block_by,
            group_by=self.group_by,
            score=self.score,
            choices=list(self.choices),
            candidates={name: c.to_dict() for name, c in self.candidates.items()},
        )

    def to_json(self):
        return json.dumps(self.to_dict(), allow_nan=False)

    @classmethod
    def from_dict(cls, data):
        d = dict(data)
        if d.pop("type", None) != "cross_validation" or d.pop("version", None) != 1:
            raise ValueError("Unsupported cross-validation plan")
        return cls(
            candidates={
                k: CalibrationPlan.from_dict(v) for k, v in d.pop("candidates").items()
            },
            **d,
        )

    @classmethod
    def from_json(cls, text):
        return cls.from_dict(json.loads(text))

    def split(self, data):
        """Preview row assignments in input order without fitting or compiling."""
        rows = _records(data)
        ids = [str(_value(r, self.key)) for r in rows]
        if len(set(ids)) != len(ids):
            raise ValueError("Cross-validation requires unique observation IDs")
        blocks = defaultdict(list)
        for i, r in enumerate(rows):
            block = str(_value(r, self.block_by)) if self.block_by else ids[i]
            blocks[block].append(i)
        if len(blocks) < self.folds:
            raise ValueError("Fewer independent blocks than folds")

        # Largest blocks first, seeded tie breaks, no dependence on input order.
        def order(k):
            return -len(blocks[k]), sha256(f"{self.seed}:{k}".encode()).digest()

        sizes = [0] * self.folds
        assignments = [None] * len(rows)
        for block in sorted(blocks, key=order):
            fold = sizes.index(min(sizes))
            sizes[fold] += len(blocks[block])
            for i in blocks[block]:
                assignments[i] = dict(id=ids[i], fold=fold, block=block)
        return assignments

    def run(self, data, *, workers=None, optimize=True):
        records = _records(data)
        assignments = self.split(records)
        results = dict(assignments=assignments, folds=[], scores=[], predictions=[])
        for fold in range(self.folds):
            train, test = [], []
            for row, assignment in zip(records, assignments, strict=True):
                (test if assignment["fold"] == fold else train).append(row)
            for name, candidate in self.candidates.items():
                try:
                    fit = candidate.fit(
                        train,
                        key=self.key,
                        holdout=test,
                        group_by=self.group_by,
                        workers=workers,
                        optimize=optimize,
                    )
                    if not fit.estimation.rows["converged"]:
                        raise RuntimeError(fit.estimation.rows["status"])
                    self._collect(results, name, fold, fit)
                except (ValueError, RuntimeError) as e:
                    raise RuntimeError(
                        f"Candidate {name!r}, fold {fold} failed: {e}"
                    ) from e
        # Pool losses before taking square roots. An uneven fold must not
        # give each of its observations a different weight.
        cells = defaultdict(list)
        for row in results["folds"]:
            cells[row["candidate"], row["group"]].append(row)
        for (name, group), rows in cells.items():
            n = sum(r["n"] for r in rows)

            def pooled(key):
                power = 1 if self.choices else 2
                mean = math.fsum(r[key] ** power * r["n"] for r in rows) / n
                return mean ** (1 / power)

            model, baseline = pooled("model"), pooled("baseline")
            results["scores"].append(
                dict(
                    candidate=name,
                    group=group,
                    n=n,
                    folds=len(rows),
                    model=model,
                    baseline=baseline,
                    improvement=1 - model / baseline if baseline else None,
                )
            )
        return CrossValidationResults(self, results)

    def _collect(self, results, name, fold, fit):
        shared = dict(candidate=name, fold=fold)
        # Aggregate studies have one held-out prediction per statistic per fold.
        # For population studies, retain one prediction for each observed row.
        predictions = (
            fit.rows["residuals"]
            if fit.rows["population"] is not None
            else fit.rows["summary"]
        )
        for r in predictions:
            if r["split"] == "holdout":
                results["predictions"].append({**shared, **r})
        if self.choices:
            scores = fit.choice_scores(self.choices)
        else:
            scores = []
            reference = next(
                r["observed"]
                for r in fit.rows["summary"]
                if r["output"] == self.score
                and r["split"] == "training"
                and r["group"] is None
            )
            for row in fit.rows["summary"]:
                if row["output"] != self.score or row["split"] != "holdout":
                    continue
                if row["rmse"] is None:
                    # Each prediction concerns the entire held-out statistic.
                    model = abs(row["gap"])
                    baseline = abs(row["observed"] - reference)
                else:
                    model = row["rmse"]
                    baseline = row["baseline_rmse"]
                scores.append(
                    dict(
                        split="holdout",
                        group=row["group"],
                        n=row["n"],
                        model=model,
                        baseline=baseline,
                    )
                )
        for r in scores:
            if r["split"] == "holdout":
                results["folds"].append(
                    dict(
                        **shared,
                        group=r["group"],
                        n=r["n"],
                        model=r["model"],
                        baseline=r["baseline"],
                        estimates=fit.estimates,
                        boundary=fit.estimation.rows["boundary"],
                    )
                )


@dataclass
class CrossValidationResults:
    """Portable evaluation, including assignments, estimates and held-out predictions."""

    plan: CrossValidation
    rows: dict

    @property
    def scores(self):
        return SimulationResults._table(self.rows["scores"])

    @property
    def folds(self):
        return SimulationResults._table(self.rows["folds"])

    @property
    def predictions(self):
        return SimulationResults._table(self.rows["predictions"])

    @property
    def assignments(self):
        return SimulationResults._table(self.rows["assignments"])

    def to_json(self):
        return json.dumps(
            dict(
                type="cross_validation_results",
                version=1,
                plan=self.plan.to_dict(),
                rows=self.rows,
            ),
            allow_nan=False,
        )

    @classmethod
    def from_json(cls, text):
        d = json.loads(text)
        if d.get("type") != "cross_validation_results" or d.get("version") != 1:
            raise ValueError("Unsupported cross-validation results")
        return cls(CrossValidation.from_dict(d["plan"]), d["rows"])

    def report(self, path, *, title="Model comparison"):
        from .calibration_report import render_comparison

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render_comparison(self, title), encoding="utf-8")
        return path
