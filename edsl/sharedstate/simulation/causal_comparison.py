"""Paired, finite changes from experimental grids. No model fitting or calls."""

from dataclasses import dataclass
from itertools import product
import math
from pathlib import Path
from statistics import fmean, stdev

from .causal import Hypothesis, _number, _Serializable
from .runner import SimulationResults


def _se(values):
    return stdev(values) / math.sqrt(len(values)) if len(values) > 1 else None


def _history(h, result, seeds, cells):
    """Align by the same key as final outcomes, independent of table order."""
    trials = {}
    for row in result.rows.get("rounds", []):
        key = tuple(row["param." + k] for k in h.vary)
        seed, t = row["seed"], row["round"]
        if key not in cells or seed not in cells[key] or type(t) is not int or t < 0:
            raise ValueError("Unexpected seed, treatment cell or round in history")
        by_time = trials.setdefault((key, seed), {})
        if t in by_time:
            raise ValueError("Duplicate round in trial history")
        by_time[t] = row
    for row in result.rows["runs"]:
        key = tuple(row["param." + k] for k in h.vary)
        by_time = trials.get((key, row["seed"]), {})
        end = row.get("round")
        if (
            type(end) is not int
            or not by_time
            or len(by_time) != end + 1
            or max(by_time) != end
        ):
            raise ValueError(
                "Expected complete history from round zero. Run the plan with history enabled."
            )
        if any(by_time[end][y] != row[y] for y in h.measure):
            raise ValueError("Final outcomes differ from the recorded history")

    def values(key, seed, y):
        trial = trials[key, seed]
        return tuple(_number(trial[t][y]) for t in range(len(trial)))

    return {
        key: {y: tuple(values(key, s, y) for s in seeds) for y in h.measure}
        for key in cells
    }


@dataclass(frozen=True)
class CausalComparison(_Serializable):
    """One response for each model, treatment cell, outcome and shared seed.

    Keep only the declared measurements. Omit participant prompts, decision logs,
    proposal jobs, unrelated parameters and traces. The first model is the
    reference. Reconstruct summaries from these measurements on reload.
    """

    hypothesis: Hypothesis
    paths: dict
    treatment: str
    baseline: object
    tolerance: float
    seeds: tuple
    models: dict
    history: dict | None

    @classmethod
    def build(cls, scm, runs, treatment, baseline, tolerance, history):
        h = scm.hypothesis
        if not isinstance(runs, dict) or not runs:
            raise ValueError("Supply a named set of simulation results")
        if treatment not in h.vary:
            raise ValueError(f"Unknown treatment {treatment!r}")
        levels = h.vary[treatment]
        if baseline is None:
            baseline = levels[0]
        if isinstance(baseline, bool) or baseline not in levels:
            raise ValueError(f"Choose a baseline from {levels}")
        if _number(tolerance) < 0:
            raise ValueError("Tolerance must be nonnegative")

        seeds = None
        models = {}
        histories = {} if history else None
        for name, result in runs.items():
            if not isinstance(name, str) or not name.strip():
                raise ValueError("Supply nonempty model labels")
            if not isinstance(result, SimulationResults):
                raise ValueError(f"{name} needs SimulationResults")
            rows, ids = scm._grid(result)
            if seeds is None:
                seeds = tuple(sorted(set(ids)))
            elif set(ids) != set(seeds):
                raise ValueError(f"{name} does not have the same trial seeds")
            cells = {}
            for row, seed in zip(rows, ids):
                key = tuple(row[k] for k in h.vary)
                cells.setdefault(key, {})[seed] = row
            models[name] = {
                key: {y: tuple(_number(cell[s][y]) for s in seeds) for y in h.measure}
                for key, cell in cells.items()
            }
            if history:
                histories[name] = _history(h, result, seeds, cells)
        return cls(
            h, scm.paths, treatment, baseline, tolerance, seeds, models, histories
        )

    @property
    def reference(self):
        return next(iter(self.models))

    def _prediction(self, outcome, level):
        # A signed direct path generally does not predict a total effect when
        # another measured outcome is also a parent. Leave these exploratory.
        parents = self.paths[outcome]
        h = self.hypothesis
        sign = parents.get(self.treatment, "unknown")
        if sign == "unknown" or parents.keys() - h.vary.keys():
            return None
        increase = h.encode(self.treatment, level) > h.encode(
            self.treatment, self.baseline
        )
        return "higher" if increase == (sign == "positive") else "lower"

    def _cells(self):
        h = self.hypothesis
        axis = list(h.vary).index(self.treatment)
        for key in product(*h.vary.values()):
            level = key[axis]
            if level == self.baseline:
                continue
            base = key[:axis] + (self.baseline,) + key[axis + 1 :]
            fixed = dict(zip(h.vary, key))
            del fixed[self.treatment]
            yield key, base, level, fixed

    def _pattern_groups(self):
        """Group the same trials across outcomes, without assuming independence."""
        outcomes = self.hypothesis.measure
        n = len(self.seeds)

        def direction(delta):
            if delta > self.tolerance:
                return "higher"
            if delta < -self.tolerance:
                return "lower"
            return "unchanged"

        for key, base, level, fixed in self._cells():
            for name, cells in self.models.items():
                groups = {}
                for i in range(n):
                    pattern = tuple(
                        direction(_number(cells[key][y][i] - cells[base][y][i]))
                        for y in outcomes
                    )
                    groups.setdefault(pattern, []).append(i)
                for pattern, ids in sorted(groups.items(), key=lambda p: -len(p[1])):
                    yield key, ids, dict(
                        model=name,
                        treatment=self.treatment,
                        baseline=self.baseline,
                        level=level,
                        fixed=fixed,
                        directions=dict(zip(outcomes, pattern)),
                        count=len(ids),
                        n=n,
                        share=len(ids) / n,
                        example_seed=self.seeds[ids[0]],
                    )

    @property
    def patterns(self):
        """Observed combinations of outcome directions within matched trials."""
        return SimulationResults._table([row for _, _, row in self._pattern_groups()])

    def _contrasts(self):
        for key, base, level, fixed in self._cells():
            for outcome in self.hypothesis.measure:
                for name, cells in self.models.items():
                    before, after = cells[base][outcome], cells[key][outcome]
                    delta = tuple(_number(b - a) for a, b in zip(before, after))
                    if name == self.reference:
                        reference = delta
                    gap = tuple(_number(d - r) for d, r in zip(delta, reference))
                    labels = dict(
                        model=name,
                        outcome=outcome,
                        treatment=self.treatment,
                        baseline=self.baseline,
                        level=level,
                        fixed=fixed,
                        expected=self._prediction(outcome, level),
                    )
                    yield labels, before, after, delta, gap

    def summaries(self):
        """Monte Carlo uncertainty uses the sample deviation of within-seed changes."""
        for labels, before, after, delta, gap in self._contrasts():
            lower = sum(x < -self.tolerance for x in delta)
            higher = sum(x > self.tolerance for x in delta)
            is_reference = labels["model"] == self.reference
            opposite = {"higher": lower, "lower": higher}.get(labels["expected"])
            example = None
            if opposite:
                extreme = min if labels["expected"] == "higher" else max
                example = self.seeds[delta.index(extreme(delta))]
            yield dict(
                **labels,
                n=len(delta),
                baseline_mean=fmean(before),
                mean=fmean(after),
                change=fmean(delta),
                standard_error=_se(delta),
                lower=lower,
                unchanged=len(delta) - lower - higher,
                higher=higher,
                opposite=opposite,
                opposite_seed=example,
                reference=self.reference,
                difference=None if is_reference else fmean(gap),
                difference_se=None if is_reference else _se(gap),
            )

    @property
    def summary(self):
        """EDSL Dataset of paired contrasts, grouped by all other treatments."""
        return SimulationResults._table(list(self.summaries()))

    @property
    def pairs(self):
        """Inspect individual outcomes, joined by treatment settings and seed."""
        return SimulationResults._table(
            [
                dict(
                    **labels,
                    seed=s,
                    before=a,
                    after=b,
                    change=d,
                    difference=g if labels["model"] != self.reference else None,
                )
                for labels, before, after, delta, gap in self._contrasts()
                for s, a, b, d, g in zip(self.seeds, before, after, delta, gap)
            ]
        )

    def to_dict(self):
        return dict(
            type="causal_comparison",
            version=1,
            hypothesis=self.hypothesis.to_dict(),
            paths={y: dict(p) for y, p in self.paths.items()},
            treatment=self.treatment,
            baseline=self.baseline,
            tolerance=self.tolerance,
            seeds=list(self.seeds),
            history=self.history is not None,
            models=[
                dict(
                    name=name,
                    cells=[
                        dict(
                            levels=dict(zip(self.hypothesis.vary, key)),
                            outcomes={y: list(v) for y, v in cells[key].items()},
                            **(
                                {
                                    "rounds": {
                                        y: [list(trial) for trial in column]
                                        for y, column in self.history[name][key].items()
                                    }
                                }
                                if self.history is not None
                                else {}
                            ),
                        )
                        for key in product(*self.hypothesis.vary.values())
                    ],
                )
                for name, cells in self.models.items()
            ],
        )

    @classmethod
    def from_dict(cls, data):
        if data.get("type") != "causal_comparison" or data.get("version") != 1:
            raise ValueError("Expected a version 1 causal comparison")
        h = Hypothesis.from_dict(data["hypothesis"])
        runs = {}
        for model in data["models"]:
            name = model["name"]
            if name in runs:
                raise ValueError("Duplicate model label")
            rows, rounds = [], []
            for cell in model["cells"]:
                if set(cell["levels"]) != set(h.vary):
                    raise ValueError("Expected all treatment levels")
                params = {"param." + k: v for k, v in cell["levels"].items()}
                outcomes = cell["outcomes"]
                if set(outcomes) != set(h.measure) or any(
                    len(v) != len(data["seeds"]) for v in outcomes.values()
                ):
                    raise ValueError("Expected one observation per seed and outcome")
                if data["history"]:
                    history = cell["rounds"]
                    if set(history) != set(h.measure) or any(
                        len(v) != len(data["seeds"]) for v in history.values()
                    ):
                        raise ValueError("Expected one history per seed and outcome")
                for i, seed in enumerate(data["seeds"]):
                    rows.append(
                        dict(
                            seed=seed,
                            rejections=0,
                            **params,
                            **{y: outcomes[y][i] for y in h.measure},
                        )
                    )
                    if data["history"]:
                        series = [history[y][i] for y in h.measure]
                        rows[-1]["round"] = len(series[0]) - 1
                        for t, values in enumerate(zip(*series, strict=True)):
                            rounds.append(
                                dict(
                                    seed=seed,
                                    round=t,
                                    **params,
                                    **dict(zip(h.measure, values)),
                                )
                            )
            runs[name] = SimulationResults({"runs": rows, "rounds": rounds})
        return h.scm(data["paths"]).compare(
            runs,
            treatment=data["treatment"],
            baseline=data["baseline"],
            tolerance=data["tolerance"],
            history=data["history"],
        )

    def html(self):
        """Build an offline explorer with the declared outcome values and seeds."""
        from .comparison_report import render

        return render(self)

    def report(self, path):
        path = Path(path)
        path.write_text(self.html(), encoding="utf-8")
        return path
