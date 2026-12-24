"""Small, frozen feedforward networks for shared-state expressions.

Rows correspond to output units. Training frameworks are only needed at export
time. A serialized policy always contains its coefficients, never a file path.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import json
import math
from numbers import Real
from pathlib import Path

from .dsl import Expr, expr
from .resources import Budget, ExecutionLimits

_ACTIVATIONS = ("linear", "relu", "sigmoid", "tanh", "softmax")


@dataclass(frozen=True)
class Dense:
    """Fully connected layer with one bias per output unit."""

    units: int
    activation: str = "linear"

    def __post_init__(self):
        if type(self.units) is not int or self.units < 1:
            raise ValueError("Dense units must be a positive integer")
        if not isinstance(self.activation, str) or self.activation not in _ACTIVATIONS:
            raise ValueError(f"Expected an activation in {_ACTIVATIONS}")


def _sequence(value, name):
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError(f"Expected a nonempty sequence of {name}")
    return value


def _number(value):
    if isinstance(value, Real) and not isinstance(value, bool):
        try:
            if math.isfinite(value):
                return float(value)
        except OverflowError:
            pass
    raise ValueError("Neural network values must be finite numbers")


def validate_network(spec, arity):
    """Validate even hand-edited machine JSON. Never resolve external references."""
    if not isinstance(spec, dict) or set(spec) != {"version", "inputs", "layers"}:
        raise ValueError("Expected neural network version, inputs and layers")
    if type(spec["version"]) is not int or spec["version"] != 1:
        raise ValueError("Unsupported neural network version")
    names = _sequence(spec["inputs"], "input names")
    valid = all(isinstance(k, str) and k for k in names)
    if not valid or len(set(names)) != len(names):
        raise ValueError("Network inputs must be unique nonempty strings")
    if arity != len(names):
        raise ValueError(f"Expected {len(names)} network inputs, got {arity}")
    width = arity
    for i, layer in enumerate(_sequence(spec["layers"], "layers")):
        if not isinstance(layer, dict) or set(layer) != {
            "activation",
            "weights",
            "bias",
        }:
            raise ValueError(f"Layer {i} requires activation, weights and bias")
        rows = _sequence(layer["weights"], "weight rows")
        bias = _sequence(layer["bias"], "biases")
        Dense(len(rows), layer["activation"])
        if len(bias) != len(rows):
            raise ValueError(f"Layer {i} needs one bias per output unit")
        for j, row in enumerate(rows):
            if len(_sequence(row, "coefficients")) != width:
                raise ValueError(f"Layer {i} row {j} needs {width} weights")
            for value in row:
                _number(value)
            _number(bias[j])
        width = len(rows)
    return width


def forward(spec, features, budget=None):
    """Evaluate each layer once. Keep accumulation order identical to Rust."""
    validate_network(spec, len(features))
    values = [_number(x) for x in features]
    for layer in spec["layers"]:
        rows, activation = layer["weights"], layer["activation"]
        if budget is not None:
            budget.charge(len(rows) * (len(values) + 1))
        outputs = []
        for row, bias in zip(rows, layer["bias"]):
            z = float(bias)
            for x, weight in zip(values, row):
                z += x * float(weight)
            if not math.isfinite(z):
                raise ValueError("Non-finite neural network result")
            if activation == "relu":
                z = max(0.0, z)
            elif activation == "sigmoid":
                e = math.exp(-abs(z))
                z = (1.0 if z >= 0 else e) / (1.0 + e)
            elif activation == "tanh":
                z = math.tanh(z)
            outputs.append(z)
        if activation == "softmax":
            high = max(outputs)
            total = 0.0
            for j, z in enumerate(outputs):
                outputs[j] = math.exp(z - high)
                total += outputs[j]
            outputs = [x / total for x in outputs]
        values = outputs
    return values[0] if len(values) == 1 else values


class NeuralNetwork:
    """A fixed policy with ordered feature names, dense layers and JSON weights.

    Use predict() to construct an EDSL expression. Use forward() for a numeric
    check outside a machine. One output is a scalar, multiple outputs a sequence.
    """

    def __init__(self, inputs, layers, weights):
        layers = _sequence(layers, "Dense layers")
        if isinstance(weights, (str, Path)):
            weights = json.loads(Path(weights).read_text(encoding="utf-8"))
        if len(_sequence(weights, "weight records")) != len(layers):
            raise ValueError("Expected one weight record per layer")
        records = []
        for i, (dense, record) in enumerate(zip(layers, weights)):
            if not isinstance(dense, Dense):
                raise ValueError("Expected Dense layers")
            if not isinstance(record, dict) or set(record) != {"weights", "bias"}:
                raise ValueError(f"Layer {i} requires weights and bias")
            if len(_sequence(record["weights"], "weight rows")) != dense.units:
                raise ValueError(f"Layer {i} needs {dense.units} output rows")
            records.append({"activation": dense.activation, **record})
        self._load({"version": 1, "inputs": inputs, "layers": records})

    def _load(self, spec):
        Budget(ExecutionLimits()).tree(spec, ast=True)
        if not isinstance(spec, dict):
            raise ValueError("Expected a neural network object")
        names = _sequence(spec.get("inputs"), "input names")
        validate_network(spec, len(names))
        # Normalize tuples and numeric literals for a stable portable representation.
        self._spec = {
            "version": 1,
            "inputs": list(names),
            "layers": [
                {
                    "activation": layer["activation"],
                    "weights": [list(map(float, row)) for row in layer["weights"]],
                    "bias": list(map(float, layer["bias"])),
                }
                for layer in spec["layers"]
            ],
        }

    @property
    def inputs(self):
        return tuple(self._spec["inputs"])

    @property
    def layers(self):
        return tuple(
            Dense(len(x["bias"]), x["activation"]) for x in self._spec["layers"]
        )

    def _bind(self, args, named):
        if named:
            if args or named.keys() != set(self.inputs):
                raise ValueError(f"Supply exactly these named features: {self.inputs}")
            return tuple(named[k] for k in self.inputs)
        if len(args) != len(self.inputs):
            raise ValueError(
                f"Expected {len(self.inputs)} network inputs, got {len(args)}"
            )
        return args

    def predict(self, *features, **named) -> Expr:
        """Build a symbolic prediction, binding features by position or name."""
        return expr("neural_network", *self._bind(features, named), **self.to_dict())

    def forward(self, *features, **named):
        """Score one numeric observation without constructing a machine."""
        return forward(self._spec, self._bind(features, named))

    def to_dict(self):
        return deepcopy(self._spec)

    def to_json(self):
        return json.dumps(self._spec, allow_nan=False)

    @classmethod
    def from_dict(cls, data):
        network = cls.__new__(cls)
        network._load(data)
        return network

    @classmethod
    def from_json(cls, payload):
        return cls.from_dict(json.loads(payload))

    @classmethod
    def from_sklearn(cls, model, *, inputs):
        """Import a fitted sklearn MLP's dense layers. Supply any preprocessing separately."""
        names = {
            "identity": "linear",
            "logistic": "sigmoid",
            "relu": "relu",
            "tanh": "tanh",
            "softmax": "softmax",
        }
        try:
            matrices, biases = model.coefs_, model.intercepts_
            hidden, output = names[model.activation], names[model.out_activation_]
        except (KeyError, AttributeError) as exc:
            raise ValueError(
                "Expected a fitted sklearn MLP with supported activations"
            ) from exc
        if len(matrices) != len(biases):
            raise ValueError("Mismatched MLP weights and biases")
        layers = []
        weights = []
        for i, (matrix, bias) in enumerate(zip(matrices, biases)):
            layers.append(
                Dense(len(bias), output if i == len(matrices) - 1 else hidden)
            )
            weights.append({"weights": matrix.T.tolist(), "bias": bias.tolist()})
        return cls(inputs, layers, weights)

    @classmethod
    def from_torch(cls, model, *, inputs):
        """Snapshot a torch.nn.Sequential of Linear layers and optional activations.

        Only import known layer types. Custom forward methods or unsupported
        components require an explicit export and a prediction parity check.
        """
        from torch import nn

        if type(model) is not nn.Sequential:
            raise ValueError("Expected a torch.nn.Sequential")
        activations = {
            nn.ReLU: "relu",
            nn.Sigmoid: "sigmoid",
            nn.Tanh: "tanh",
            nn.Softmax: "softmax",
        }
        layers = []
        weights = []
        for module in model:
            if type(module) is nn.Linear:
                layers.append(Dense(module.out_features))
                weights.append(
                    {
                        "weights": module.weight.detach().cpu().tolist(),
                        "bias": (
                            [0.0] * module.out_features
                            if module.bias is None
                            else module.bias.detach().cpu().tolist()
                        ),
                    }
                )
            elif (
                type(module) in activations
                and layers
                and layers[-1].activation == "linear"
            ):
                if type(module) is nn.Softmax and module.dim not in (-1, 1):
                    raise ValueError("Softmax must operate over output units")
                layers[-1] = Dense(layers[-1].units, activations[type(module)])
            else:
                raise ValueError(f"Unsupported layer or order: {type(module).__name__}")
        return cls(inputs, layers, weights)
