"""Estimation and intervention prediction for additive, recursive SCMs."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math

from .causal import SCM, _number, _Serializable
from .runner import SimulationResults


@dataclass(frozen=True)
class FittedSCM(_Serializable):
    scm: SCM
    equations: dict
    n: int
    covariance: str
    data_hash: str

    def to_dict(self):
        return dict(
            type="fitted_scm",
            version=1,
            scm=self.scm.to_dict(),
            equations=self.equations,
            n=self.n,
            covariance=self.covariance,
            data_hash=self.data_hash,
        )

    @classmethod
    def from_dict(cls, data):
        if data.get("type") != "fitted_scm" or data.get("version") != 1:
            raise ValueError("Expected a version 1 fitted SCM")
        scm = SCM.from_dict(data["scm"])
        equations = data["equations"]
        if equations.keys() != scm.paths.keys():
            raise ValueError("Unexpected fitted equations")
        for y, parents in scm.paths.items():
            if "error" in equations[y]:
                if set(equations[y]) != {"error"} or not isinstance(
                    equations[y]["error"], str
                ):
                    raise ValueError("Invalid equation diagnostic")
                continue
            for key in ("coefficients", "standard_errors"):
                values = equations[y][key]
                if values.keys() != {"intercept", *parents}:
                    raise ValueError("Unexpected fitted terms")
                for v in values.values():
                    _number(v)
        return cls(scm, equations, data["n"], data["covariance"], data["data_hash"])

    @property
    def issues(self):
        """Reasons why individual equations could not be estimated."""
        return {y: eq["error"] for y, eq in self.equations.items() if "error" in eq}

    @property
    def effects(self):
        """One EDSL Dataset row per prespecified path."""
        return SimulationResults._table(
            [
                dict(
                    cause=x,
                    outcome=y,
                    expected=sign,
                    estimate=self.equations[y].get("coefficients", {}).get(x),
                    standard_error=self.equations[y].get("standard_errors", {}).get(x),
                )
                for y, p in self.scm.paths.items()
                for x, sign in p.items()
            ]
        )

    def predict(self, **interventions):
        """Propagate means in causal order, replacing any intervened equation."""
        h = self.scm.hypothesis
        if (
            h.vary.keys() - interventions.keys()
            or interventions.keys() - h.vary.keys() - self.scm.paths.keys()
        ):
            raise ValueError("Supply all treatments and only declared variables")
        values = {k: h.encode(k, v) for k, v in interventions.items()}
        for y, parents in self.scm.paths.items():
            if y not in values:
                if "error" in self.equations[y]:
                    raise ValueError(self.equations[y]["error"])
                coef = self.equations[y]["coefficients"]
                values[y] = coef["intercept"] + sum(
                    coef[x] * values[x] for x in parents
                )
        return {y: values[y] for y in h.measure}


def estimate(scm, rows, clusters=None, *, allow_partial=False):
    """OLS with HC3 or seed-clustered CR1 sandwich covariance."""
    import numpy as np

    names = [*scm.hypothesis.vary, *scm.paths]
    if not rows or any(any(k not in row for k in names) for row in rows):
        raise ValueError("Missing SCM observations")
    data = [{k: scm.hypothesis.encode(k, row[k]) for k in names} for row in rows]
    equations = {}
    n = len(rows)
    for y, parents in scm.paths.items():
        terms = ["intercept", *parents]
        k = len(terms)
        if n <= k:
            raise ValueError(f"Need more rows than coefficients for {y}")
        x = np.array([[1, *(r[p] for p in parents)] for r in data], dtype=float)
        target = np.array([r[y] for r in data], dtype=float)
        beta, _, rank, _ = np.linalg.lstsq(x, target, rcond=None)
        if rank != k:
            message = f"Rank deficient design for {y}"
            fixed = [p for p in parents if len({r[p] for r in data}) == 1]
            if fixed:
                message += ". No variation in " + ", ".join(fixed)
            if not allow_partial:
                raise ValueError(message)
            equations[y] = {"error": message}
            continue
        # With an intercept, a constant outcome has exactly zero slopes.
        # Roundoff from least squares can otherwise suggest a signed effect
        # even when a market holds its posted price fixed in every run.
        if np.all(target == target[0]):
            beta[0], beta[1:] = target[0], 0.0
        residual = target - x @ beta
        # Each row's influence on all coefficients, avoiding X'X inversion.
        inverse = np.linalg.pinv(x)
        if clusters is None:
            leverage = (inverse.T * x).sum(axis=1)
            if np.any(1 - leverage < 1e-10):
                raise ValueError(f"HC3 undefined at unit leverage for {y}")
            scores = inverse.T * (residual / (1 - leverage))[:, None]
        else:
            labels, index = np.unique(clusters, return_inverse=True)
            g = len(labels)
            scores = np.zeros((g, k))
            np.add.at(scores, index, inverse.T * residual[:, None])
            scores *= math.sqrt(g / (g - 1) * (n - 1) / (n - k))
        total = float(np.sum((target - target.mean()) ** 2))
        equations[y] = dict(
            coefficients=dict(zip(terms, beta.tolist())),
            standard_errors=dict(zip(terms, np.linalg.norm(scores, axis=0).tolist())),
            r_squared=1 - float(residual @ residual) / total if total else None,
        )
    digest = hashlib.sha256(
        json.dumps([data, clusters], sort_keys=True, allow_nan=False).encode()
    ).hexdigest()
    return FittedSCM(
        scm, equations, n, "HC3" if clusters is None else "CR1 by seed", digest
    )
