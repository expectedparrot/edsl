"""Panel mixed logit with independent, persistent normal taste coefficients."""

from __future__ import annotations

from collections.abc import Mapping
from itertools import product
import math
from numbers import Integral

from .choice import (
    ChoiceModel,
    MultinomialLogit,
    _number,
    _text,
    _training_data,
    _uniform,
)
from .dsl import Expr, current, expr, let, local


def _actor_id(actor):
    if isinstance(actor, Integral) and not isinstance(actor, bool):
        return str(int(actor))
    if not isinstance(actor, str) or not actor:
        raise ValueError("Expected a nonempty actor ID or integer")
    return actor


def _normal(seed, actor, feature):
    # Box-Muller. 1 - U lies in (0, 1], including when the draw is zero.
    u = _uniform(seed, actor, scope="mixed.radius.v1:" + feature)
    v = _uniform(seed, actor, scope="mixed.angle.v1:" + feature)
    radius = expr("sqrt", expr("log", expr("subtract", 1.0, u)) * -2.0)
    return radius * expr("cos", v * math.tau)


def _choice_draw(seed, actor, key):
    return _uniform(seed, key, scope=expr("concat", "mixed.choice.v1:", actor))


class MixedLogit(ChoiceModel):
    """A normal distribution over logit coefficients, one draw per actor.

    Features omitted from stddevs stay fixed. The same trial seed and actor
    ID recover the same coefficients regardless of command order. Change
    the decision key for each new occasion.
    """

    def __init__(self, means, stddevs, *, outside_option=None, id_column="id"):
        self._base = MultinomialLogit(
            means, outside_option=outside_option, id_column=id_column
        )
        if not isinstance(stddevs, Mapping) or not stddevs.keys() <= self.means.keys():
            raise ValueError("Standard deviations must name features in means")
        self._stddevs = {k: _number(v) for k, v in stddevs.items()}
        if any(v < 0 for v in self._stddevs.values()):
            raise ValueError("Standard deviations must be nonnegative")

    @property
    def means(self):
        return self._base.coefficients

    @property
    def stddevs(self):
        return self._stddevs.copy()

    @property
    def outside_option(self):
        return self._base.outside_option

    @property
    def id_column(self):
        return self._base.id_column

    def prepare(self, alternatives):
        return self._base.prepare(alternatives)

    def to_dict(self):
        return dict(
            type="mixed_logit",
            version=1,
            means=self.means,
            stddevs=self.stddevs,
            outside_option=self.outside_option,
            id_column=self.id_column,
        )

    @classmethod
    def from_dict(cls, data):
        if (
            not isinstance(data, dict)
            or set(data)
            != {"type", "version", "means", "stddevs", "outside_option", "id_column"}
            or data["type"] != "mixed_logit"
            or type(data["version"]) is not int
            or data["version"] != 1
        ):
            raise ValueError("Invalid mixed logit specification")
        return cls(
            data["means"],
            data["stddevs"],
            outside_option=data["outside_option"],
            id_column=data["id_column"],
        )

    def _coefficients(self, seed, actor):
        means = self.means
        for name, sd in self._stddevs.items():
            if sd:
                means[name] = _normal(seed, actor, name) * sd + means[name]
        return means

    def _conditional(self, coefficients):
        return MultinomialLogit(
            coefficients, outside_option=self.outside_option, id_column=self.id_column
        )

    def for_actor(self, actor, *, seed):
        """Return this actor's persistent, inspectable multinomial logit."""
        from .dsl_runtime import Runtime

        values = self._coefficients(seed, _actor_id(actor))
        return self._conditional(Runtime().evaluate(values, {}))

    def probabilities(self, alternatives, *, order=15):
        """Population shares by Gaussian quadrature. Use for_actor for conditional shares."""
        rows = self.prepare(alternatives)
        names = [k for k, sd in self._stddevs.items() if sd]
        if not names:
            return self._base.probabilities(rows)
        nodes, weights = _quadrature(order, len(names))
        totals = {}
        for z, weight in zip(nodes, weights):
            coeff = self.means
            for name, value in zip(names, z):
                coeff[name] += self._stddevs[name] * float(value)
            for k, p in self._conditional(coeff).probabilities(rows).items():
                totals[k] = totals.get(k, 0.0) + float(weight) * p
        return totals

    def sample(self, alternatives, *, actor, seed, key="choice"):
        """Sample one decision given a persistent actor and a decision key."""
        from .dsl_runtime import Runtime

        policy = self.for_actor(actor, seed=seed)
        draw = Runtime().evaluate(_choice_draw(seed, _actor_id(actor), key), {})
        return policy._sample(alternatives, draw)

    def _process_choice(self, alternatives, *, actor, key):
        return self.choose(alternatives, actor=actor, key=key)

    def choose(self, alternatives, *, actor, seed=None, key=None):
        """Build a portable decision with an explicit stable actor ID."""
        if not isinstance(alternatives, Expr):
            alternatives = self.prepare(alternatives)
            if not alternatives:
                return self._base.choose([])
        actor = expr("concat", actor) if isinstance(actor, Expr) else _actor_id(actor)
        if key is None:
            key = current("key") if seed is None else "choice"
        if seed is None:
            seed = current("seed")
        # Bind the draw once outside the alternative loop. Use a vector to
        # keep arbitrary feature names out of the generated record schema.
        coefficients = self._coefficients(seed, actor)
        inputs = dict(
            pool=alternatives,
            beta=list(coefficients.values()),
            draw=_choice_draw(seed, actor, key),
        )
        bound = local("mixed")
        beta = {k: bound.get("beta").at(i) for i, k in enumerate(coefficients)}
        return let(
            "mixed",
            inputs,
            self._base._expression(bound.get("pool"), bound.get("draw"), beta),
        )

    @classmethod
    def fit(
        cls,
        choice_sets,
        chosen,
        *,
        actor_ids,
        features,
        random_features,
        outside_option=None,
        id_column="id",
        order=15,
        max_iter=200,
    ):
        """Estimate means and independent standard deviations by panel likelihood.

        Supply one actor ID per decision. All observations for the same ID
        share a coefficient vector inside the integral. Gaussian quadrature
        uses order nodes per random feature. Requires NumPy and SciPy.
        """
        try:
            import numpy as np
            from scipy.optimize import minimize
        except ImportError as exc:
            raise ImportError("Install numpy and scipy to fit a MixedLogit") from exc

        if type(max_iter) is not int or max_iter < 1:
            raise ValueError("Expected positive max_iter")
        if isinstance(random_features, str):
            raise ValueError("Expected a sequence of random feature names")
        random_features = tuple(map(_text, random_features))
        features, x, offsets, starts, group = _training_data(
            choice_sets, chosen, features, outside_option, id_column
        )
        if (
            not random_features
            or len(set(random_features)) != len(random_features)
            or not set(random_features).issubset(features)
        ):
            raise ValueError("Expected unique random features drawn from features")
        columns = [features.index(name) for name in random_features]
        scale = np.max(np.abs(x), axis=0)
        if np.any(scale == 0) or np.linalg.matrix_rank(x / scale) < len(features):
            raise ValueError("Coefficients are not identified by within-set variation")
        x /= scale
        nodes, weights = _quadrature(order, len(columns))
        panels = _panels(actor_ids, x, offsets, starts, group, len(weights))
        dim = len(features)

        def objective(params):
            return _panel_loss(
                panels, params[:dim], params[dim:], columns, nodes, weights
            )

        # Start inside the nonnegative orthant. A zero spread has zero
        # first derivative by symmetry, even when positive spreads fit better.
        result = minimize(
            objective,
            np.r_[np.zeros(dim), np.ones(len(columns))],
            method="L-BFGS-B",
            jac=True,
            bounds=[(None, None)] * dim + [(0, None)] * len(columns),
            options={"maxiter": max_iter, "ftol": 1e-11},
        )
        if not result.success or not np.isfinite(result.fun):
            raise ValueError(f"Mixed logit fit did not converge: {result.message}")
        return cls(
            means=dict(zip(features, result.x[:dim] / scale)),
            stddevs=dict(zip(random_features, result.x[dim:] / scale[columns])),
            outside_option=outside_option,
            id_column=id_column,
        )

    def log_likelihood(self, choice_sets, chosen, *, actor_ids, order=15):
        """Evaluate the joint log likelihood of the observed choice panels."""
        import numpy as np

        features, x, offsets, starts, group = _training_data(
            choice_sets, chosen, self.means, self.outside_option, self.id_column
        )
        columns = [features.index(k) for k in self._stddevs if self._stddevs[k]]
        nodes, weights = _quadrature(order, len(columns))
        panels = _panels(actor_ids, x, offsets, starts, group, len(weights))
        means = np.asarray(list(self.means.values()))
        spread = np.asarray([self._stddevs[features[j]] for j in columns])
        return -_panel_loss(panels, means, spread, columns, nodes, weights)[0]


def _quadrature(order, dimensions):
    """Product Gauss-Hermite nodes and weights for independent standard normals."""
    import numpy as np

    if (
        type(order) is not int
        or order < 2
        or order > 100
        or dimensions > 12
        or order**dimensions > 4096
    ):
        raise ValueError("Use order 2 to 100 with at most 4096 joint quadrature nodes")
    if not dimensions:
        return np.empty((1, 0)), np.ones(1)
    x, w = np.polynomial.hermite.hermgauss(order)
    grid = np.asarray(list(product(range(order), repeat=dimensions)))
    return x[grid] * math.sqrt(2), np.prod(w[grid] / math.sqrt(math.pi), axis=1)


def _panels(actor_ids, x, offsets, starts, group, n_nodes):
    """Group interleaved observations and batch without splitting an actor."""
    import numpy as np

    if actor_ids is None or isinstance(actor_ids, (str, bytes, Mapping)):
        raise ValueError("Expected one actor ID per decision")
    ids = []
    types = {}
    for actor in actor_ids:
        key = _actor_id(actor)
        numeric = isinstance(actor, Integral)
        if types.setdefault(key, numeric) != numeric:
            raise ValueError("Ambiguous actor ID shared by text and integer labels")
        ids.append(key)
    if len(ids) != len(starts):
        raise ValueError("Expected one actor ID per decision")
    _, actors = np.unique(ids, return_inverse=True)
    rows = np.argsort(actors[group], kind="stable")
    menus = group[rows]
    people = actors[menus]
    boundaries = np.r_[0, np.flatnonzero(np.diff(people)) + 1, len(rows)]
    batches = []
    i = 0
    while i < len(boundaries) - 1:
        start = boundaries[i]
        target = start + max(1, 1_000_000 // n_nodes)
        i = max(i + 1, np.searchsorted(boundaries, target, side="right") - 1)
        r = slice(start, boundaries[i])
        m = np.r_[0, np.flatnonzero(np.diff(menus[r])) + 1]
        a = people[r] - people[start]
        first = np.r_[0, np.flatnonzero(np.diff(a[m])) + 1]
        batches.append((x[rows[r]], offsets[rows[r]], m, first, a))
    return batches


def _panel_loss(batches, means, spread, columns, nodes, weights):
    """Negative log likelihood and analytic score for independent normal tastes."""
    import numpy as np

    beta = np.tile(means[:, None], (1, len(weights)))
    beta[columns] += nodes.T * spread[:, None]
    gradient = np.zeros_like(beta)
    loss = 0.0
    for x, offsets, menus, first, actors in batches:
        scores = x @ beta + offsets[:, None]
        high = np.maximum.reduceat(scores, menus, axis=0)
        lengths = np.diff(np.r_[menus, len(x)])
        scores -= np.repeat(high, lengths, axis=0)
        np.exp(scores, out=scores)
        totals = np.add.reduceat(scores, menus, axis=0)
        # Multiply conditional probabilities across the panel in log space,
        # then integrate once per actor. Normalize to get posterior node weights.
        joint = np.log(weights) - np.add.reduceat(high + np.log(totals), first, axis=0)
        top = joint.max(axis=1, keepdims=True)
        posterior = np.exp(joint - top)
        norm = posterior.sum(axis=1, keepdims=True)
        loss -= float((top + np.log(norm)).sum())
        posterior /= norm
        scores /= np.repeat(totals, lengths, axis=0)
        gradient += x.T @ (scores * posterior[actors])
    return loss, np.r_[gradient.sum(axis=1), (gradient[columns] * nodes.T).sum(axis=1)]
