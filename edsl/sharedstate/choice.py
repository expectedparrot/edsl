"""Portable discrete choice rules over variable sets of alternatives."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping, Set
import json
import math
from numbers import Real

from .dsl import (
    Expr,
    choose,
    current,
    exp,
    fold,
    let,
    local,
    map_sequence,
    reduce,
    splitmix_integer,
)

_SCALE = 1 << 53


def _number(value):
    if isinstance(value, Real) and not isinstance(value, bool):
        try:
            if math.isfinite(value):
                return float(value)
        except OverflowError:
            pass
    raise ValueError("Expected a finite numeric choice model value")


def _text(value):
    if not isinstance(value, str) or not value:
        raise ValueError("Choice IDs and feature names must be nonempty strings")
    return value


def _uniform(seed, key, *, scope="choice.logit.v1"):
    if type(seed) is int:
        seed = str(seed)
    return splitmix_integer(seed, 0, _SCALE, scope=scope, key=key) / _SCALE


class ChoiceModel(ABC):
    """A decision rule that can be inspected and embedded in a machine."""

    @abstractmethod
    def probabilities(self, alternatives):
        """Return the probability of each alternative ID."""

    @abstractmethod
    def choose(self, alternatives, *, seed=None, key=None):
        """Return a machine expression for a sampled ID."""

    def _process_choice(self, alternatives, *, actor, key):
        """Bind the actor independently of the event's position in the queue."""
        return self.choose(alternatives, key=key)

    @abstractmethod
    def prepare(self, alternatives):
        """Validate and normalize a choice set for a process plan."""

    @abstractmethod
    def to_dict(self):
        """Return the portable specification."""

    def to_json(self):
        return json.dumps(self.to_dict(), allow_nan=False)

    @classmethod
    def from_json(cls, text):
        return cls.from_dict(json.loads(text))

    @classmethod
    def from_dict(cls, data):
        if isinstance(data, dict) and data.get("type") == "mixed_logit":
            from .mixed_logit import MixedLogit

            if cls not in (ChoiceModel, MixedLogit):
                raise ValueError("Expected a multinomial logit specification")
            return MixedLogit.from_dict(data)
        if not isinstance(data, dict) or set(data) != {
            "type",
            "version",
            "coefficients",
            "outside_option",
            "id_column",
        }:
            raise ValueError("Invalid choice model specification")
        if (
            data["type"] != "multinomial_logit"
            or type(data["version"]) is not int
            or data["version"] != 1
        ):
            raise ValueError("Unsupported choice model type or version")
        return MultinomialLogit(
            data["coefficients"],
            outside_option=data["outside_option"],
            id_column=data["id_column"],
        )


class MultinomialLogit(ChoiceModel):
    """Conditional logit with shared feature coefficients and a fixed outside utility.

    Alternatives are records with distinct text IDs and numeric attributes.
    The optional outside alternative is added automatically, including when
    the supplied set is empty. Sampling follows the supplied order.
    """

    def __init__(self, coefficients, *, outside_option=None, id_column="id"):
        if not isinstance(coefficients, Mapping) or not coefficients:
            raise ValueError("Expected nonempty feature coefficients")
        self._id = _text(id_column)
        if self._id in coefficients:
            raise ValueError("The ID column cannot also be a feature")
        self._coefficients = {_text(k): _number(v) for k, v in coefficients.items()}
        self._outside = None
        if outside_option is not None:
            if not isinstance(outside_option, Mapping) or set(outside_option) not in (
                {"utility"},
                {"id", "utility"},
            ):
                raise ValueError("An outside option needs a utility and optional id")
            self._outside = dict(
                id=_text(outside_option.get("id", "outside")),
                utility=_number(outside_option["utility"]),
            )

    @property
    def coefficients(self):
        return self._coefficients.copy()

    @property
    def outside_option(self):
        return None if self._outside is None else self._outside.copy()

    @property
    def id_column(self):
        return self._id

    def to_dict(self):
        return dict(
            type="multinomial_logit",
            version=1,
            coefficients=self.coefficients,
            outside_option=self.outside_option,
            id_column=self.id_column,
        )

    def prepare(self, alternatives):
        if not isinstance(alternatives, Iterable) or isinstance(
            alternatives, (str, bytes, Mapping, Set)
        ):
            raise ValueError("Expected an iterable of alternative records")
        rows = []
        seen = {self._outside["id"]} if self._outside else set()
        for alt in alternatives:
            if not isinstance(alt, Mapping):
                raise ValueError("Expected an alternative record")
            missing = (self._coefficients.keys() | {self._id}) - alt.keys()
            if missing:
                raise ValueError(f"Missing alternative columns: {sorted(missing)}")
            name = _text(alt[self._id])
            if name in seen:
                raise ValueError(f"Duplicate alternative ID {name!r}")
            seen.add(name)
            rows.append(
                {self._id: name, **{k: _number(alt[k]) for k in self._coefficients}}
            )
        if not seen:
            raise ValueError("An empty choice set requires an outside option")
        return rows

    def utilities(self, alternatives):
        values = {}
        for row in self.prepare(alternatives):
            u = 0.0
            for k, b in self._coefficients.items():
                u += row[k] * b
            values[row[self._id]] = _number(u)
        if self._outside:
            values[self._outside["id"]] = self._outside["utility"]
        return values

    def _weights(self, alternatives):
        values = self.utilities(alternatives)
        high = max(values.values())
        total = 0.0
        for name, u in values.items():
            values[name] = math.exp(u - high)
            total += values[name]
        return values, total

    def probabilities(self, alternatives):
        weights, total = self._weights(alternatives)
        return {k: w / total for k, w in weights.items()}

    def sample(self, alternatives, *, seed, key="choice"):
        """Draw one ID with the same random stream as choose(seed=..., key=...)."""
        from .dsl_runtime import Runtime

        return self._sample(alternatives, Runtime().evaluate(_uniform(seed, key), {}))

    def _sample(self, alternatives, draw):
        weights, total = self._weights(alternatives)
        target = draw * total
        cumulative = 0.0
        for name, weight in weights.items():
            cumulative += weight
            if cumulative > target:
                return name
        raise ArithmeticError("Invalid choice weights")

    def choose(self, alternatives, *, seed=None, key=None):
        """Build a DSL expression. Bind live records via field(), arg() or a view.

        With no arguments, the stream uses the trial seed and command
        context. An explicit seed defaults to the same key as sample().
        Supply distinct keys for multiple decisions in one command.
        """
        if key is None:
            key = current("key") if seed is None else "choice"
        draw = _uniform(current("seed") if seed is None else seed, key)
        return self._expression(alternatives, draw, self._coefficients)

    def _expression(self, alternatives, draw, coefficients):
        if not isinstance(alternatives, Expr):
            alternatives = self.prepare(alternatives)
            if not alternatives:
                return Expr("concat", (self._outside["id"],))
        row = local("alternative")
        utility = None
        for name, beta in coefficients.items():
            term = row.get(name) * beta
            utility = term if utility is None else utility + term
        scores = map_sequence(
            alternatives,
            item="alternative",
            value_expr=dict(id=row.get(self._id), utility=utility),
        )
        if self._outside:
            scores = scores.appended(self.outside_option)
        # Evaluate caller-provided expressions together, before introducing
        # local names that could shadow a caller's loop variable.
        options = local("decision").get("scores")
        weights = local("weights")
        high = reduce(
            "max",
            map_sequence(options, item="opt", value_expr=local("opt").get("utility")),
        )
        # Subtract the maximum before exponentiating. Scan in input order in
        # both runtimes so a tiny probability cannot depend on a parallel sum.
        weight = exp(local("opt").get("utility") - local("high"))
        total = fold(
            weights, 0.0, item="w", accumulator="mass", body=local("mass") + local("w")
        )
        acc = local("cursor")
        mass = acc.get("mass") + local("w")
        cursor = fold(
            weights,
            dict(mass=0.0, index=0),
            item="w",
            accumulator="cursor",
            body=dict(
                mass=mass,
                index=acc.get("index") + choose(mass <= local("target"), 1, 0),
            ),
        )
        result = options.at(cursor.get("index")).get("id")
        result = let("target", local("decision").get("draw") * total, result)
        result = let(
            "weights", map_sequence(options, item="opt", value_expr=weight), result
        )
        return let(
            "decision", dict(scores=scores, draw=draw), let("high", high, result)
        )

    @classmethod
    def fit(
        cls,
        choice_sets,
        chosen,
        *,
        features,
        outside_option=None,
        id_column="id",
        l2=0.0,
        max_iter=100,
        tol=1e-8,
    ):
        """Fit shared coefficients by maximum likelihood using NumPy.

        Supply one set of available alternatives and one chosen ID per
        decision. The outside utility is fixed. Include a constant feature
        on inside alternatives to estimate their intercept relative to it.
        The optional penalty is l2 * ||beta||² / 2 on the summed loss.
        """
        try:
            import numpy as np
        except ImportError as exc:
            raise ImportError("Install numpy to fit a MultinomialLogit") from exc

        l2, tol = _number(l2), _number(tol)
        if l2 < 0 or tol <= 0 or type(max_iter) is not int or max_iter < 1:
            raise ValueError("Expected l2 >= 0, tol > 0 and positive max_iter")
        features, x, offsets, starts, group = _training_data(
            choice_sets, chosen, features, outside_option, id_column
        )
        if not l2 and np.linalg.matrix_rank(x) < len(features):
            raise ValueError("Coefficients are not identified by within-set variation")

        def objective(beta):
            u = x @ beta + offsets
            high = np.maximum.reduceat(u, starts)
            weights = np.exp(u - high[group])
            totals = np.add.reduceat(weights, starts)
            loss = (high + np.log(totals)).sum() + (l2 / 2) * (beta @ beta)
            return loss, weights / totals[group]

        beta = np.zeros(len(features))
        for _ in range(max_iter):
            loss, p = objective(beta)
            gradient = x.T @ p + l2 * beta
            # The Hessian is the sum of within-set feature covariances.
            means = np.add.reduceat(x * p[:, None], starts, axis=0)
            centered = x - means[group]
            hessian = centered.T @ (centered * p[:, None]) + l2 * np.eye(len(beta))
            try:
                step = np.linalg.solve(hessian, gradient)
            except np.linalg.LinAlgError as exc:
                raise ValueError(
                    "Singular logit fit. Check separation or use l2"
                ) from exc
            # Test changes in relative utility, independent of feature units.
            if np.max(np.abs(x @ step)) <= tol:
                return cls(
                    dict(zip(features, beta)),
                    outside_option=outside_option,
                    id_column=id_column,
                )
            scale = 1.0
            while scale >= 2**-30:
                candidate = beta - scale * step
                if objective(candidate)[0] <= loss + 1e-14 * max(1.0, loss):
                    beta = candidate
                    break
                scale *= 0.5
            else:
                break
        raise ValueError("Logit fit did not converge. Check separation or use l2")


def _training_data(choice_sets, chosen, features, outside_option, id_column):
    """Validate and center variable-size menus on the observed alternative."""
    import numpy as np

    if isinstance(features, str):
        raise ValueError("Expected a sequence of feature names")
    features = tuple(map(_text, features))
    if not features or len(set(features)) != len(features):
        raise ValueError("Expected unique nonempty features")
    if isinstance(chosen, str):
        raise ValueError("Expected one chosen ID per choice set")
    initial = MultinomialLogit(
        dict.fromkeys(features, 0.0),
        outside_option=outside_option,
        id_column=id_column,
    )
    # Flatten unequal-length sets without padding them with fake options.
    rows, offsets, starts, winners = [], [], [], []
    for i, (options, winner) in enumerate(zip(choice_sets, chosen, strict=True)):
        starts.append(len(rows))
        _text(winner)
        for opt in initial.prepare(options):
            if opt[id_column] == winner:
                winners.append(len(rows))
            rows.append([opt[k] for k in features])
            offsets.append(0.0)
        if initial._outside:
            if initial._outside["id"] == winner:
                winners.append(len(rows))
            rows.append([0.0] * len(features))
            offsets.append(initial._outside["utility"])
        if len(winners) != i + 1:
            raise ValueError(f"Chosen ID {winner!r} unavailable in choice set {i}")
    if not winners:
        raise ValueError("Expected at least one observed choice")
    x, offsets = np.asarray(rows), np.asarray(offsets)
    sizes = np.diff([*starts, len(rows)])
    group = np.repeat(np.arange(len(sizes)), sizes)
    # Subtract the chosen row so every log likelihood is -logsumexp.
    x -= x[winners][group]
    offsets -= offsets[winners][group]
    return features, x, offsets, np.asarray(starts), group
