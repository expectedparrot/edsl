"""Inference contracts, transport, numeric checks and policy-driven simulations."""

from dataclasses import replace
import json
import math
import os

import pytest

from edsl.examples.shared_state.schelling import schelling
from edsl.sharedstate import (
    Command,
    Dense,
    NeuralNetwork,
    Machine,
    MachineValidationError,
    Runtime,
    Simulation,
    StateType,
    UnsupportedCapabilityError,
    Views,
    arg,
    assign,
    field,
    state_field,
)
from edsl.sharedstate.dsl_runtime import DSLValidationError

native = pytest.mark.skipif(
    os.getenv("EDSL_TEST_RUST") != "1", reason="Optional native builds"
)


def network():
    return NeuralNetwork(
        inputs=["x", "y"],
        layers=[Dense(2, "relu"), Dense(1, "sigmoid")],
        weights=[
            {"weights": [[2, -1], [-1, 2]], "bias": [-1, 0]},
            {"weights": [[0.5, -1]], "bias": [0.25]},
        ],
    )


def scoring_machine(policy):
    return Machine(
        name="Score",
        constants={},
        fields={"score": state_field(StateType.number(), 0.0)},
        commands={
            "score": Command(
                {name: StateType.number() for name in policy.inputs},
                (
                    assign(
                        "score",
                        policy.predict(**{k: arg(k) for k in reversed(policy.inputs)}),
                    ),
                ),
            )
        },
        view={"score": field("score"), "yes": field("score") > 0.5},
    )


def test_frozen_weights_and_named_inputs(tmp_path):
    raw = [{"weights": [[2, -1]], "bias": [0.125]}]
    path = tmp_path / "coefficients.json"
    path.write_text(json.dumps(raw))
    n = NeuralNetwork(["x", "y"], [Dense(1)], path)
    n2 = NeuralNetwork(["x", "y"], [Dense(1)], raw)
    raw[0]["bias"][0] = 99
    path.write_text("no longer a weights file")
    assert n.to_dict() == n2.to_dict() == NeuralNetwork.from_json(n.to_json()).to_dict()
    assert n.forward(y=2, x=3) == 4.125
    dump = n.to_dict()
    dump["layers"][0]["bias"][0] = 89
    assert n.forward(3, 2) == 4.125
    spec = scoring_machine(n)
    assert "coefficients.json" not in spec.to_json()
    copy = Machine.from_json(spec.to_json())
    copy.validate()
    with copy.session() as session:
        session.execute("score", {"x": 3, "y": 2})
        assert session.render_view() == {"score": 4.125, "yes": True}
    assert "expression:neural_network@1" in copy.required_capabilities()["requires"]
    with pytest.raises(UnsupportedCapabilityError, match="neural_network"):
        copy.check_capabilities({"version": 1, "supported": []})


def test_scalar_expression_and_hidden_layers():
    n = network()
    for x, y in ((2, 1), (1, 2), (0, 0), (-1, 5)):
        expected = 1 / (
            1 + math.exp(-(0.25 + 0.5 * max(0, 2 * x - y - 1) - max(0, 2 * y - x)))
        )
        assert n.forward(x, y) == pytest.approx(expected)
        assert Runtime().evaluate(n.predict(x, y), {}) == pytest.approx(expected)
    assert n.forward(1000, 0) == 1
    assert n.forward(0, 1000) == 0
    for f in [
        lambda: n.predict(1),
        lambda: n.predict(x=1, z=2),
        lambda: n.forward(1, y=2),
        lambda: n.forward(True, 0),
        lambda: n.forward("a", 0),
        lambda: n.forward(1, math.nan),
    ]:
        with pytest.raises(ValueError):
            f()


def vector_policy():
    return NeuralNetwork(
        ["x"], [Dense(3, "softmax")], [{"weights": [[1], [1], [-1]], "bias": [0, 1, 0]}]
    )


def test_vector_output_and_stable_softmax():
    n = vector_policy()
    v = n.forward(999)
    assert v == pytest.approx([1 / (1 + math.e), math.e / (1 + math.e), 0])
    assert Runtime().evaluate(n.predict(999).at(1), {}) == v[1]
    with pytest.raises(MachineValidationError):
        Machine("Bad", {}, {}, {}, {"scalar": n.predict(1) / 2}).validate()


@pytest.mark.parametrize(
    "bad",
    [
        {"version": True},
        {"inputs": ["x", "x"]},
        {"inputs": []},
        {"inputs": "xy"},
        {"layers": []},
        {"layers": "file.json"},
        {"extra": "unexpected"},
        {"layers": [{"weights": [[1, 2]], "bias": [0], "activation": "arbitrary"}]},
        {"layers": [{"weights": [[1]], "bias": [0], "activation": "linear"}]},
        {"layers": [{"weights": [[True, 0]], "bias": [0], "activation": "linear"}]},
        {"layers": [{"weights": [[1, 0]], "bias": [], "activation": "linear"}]},
    ],
)
def test_invalid_serialized_specifications(bad):
    data = {**network().to_dict(), **bad}
    with pytest.raises(ValueError):
        NeuralNetwork.from_dict(data)
    spec = scoring_machine(network()).to_dict()
    spec["commands"]["score"]["effects"][0]["args"][0]["kwargs"] = data
    with pytest.raises(MachineValidationError):
        Machine.from_dict(spec).validate()


def test_invalid_inputs_and_numeric_failure():
    for units in (0, -1, True, 1.5):
        with pytest.raises(ValueError):
            Dense(units)
    for weights in [
        [],
        [{"weights": [[1], [2]], "bias": [1, 1]}],
        [{"weights": [[math.inf]], "bias": [0]}],
    ]:
        with pytest.raises(ValueError):
            NeuralNetwork(["x"], [Dense(1)], weights)
    with pytest.raises(MachineValidationError, match="neural_network"):
        Machine("Bad", {}, {}, {}, {"v": network().predict("bad", 0)}).validate()
    with pytest.raises(DSLValidationError, match="finite"):
        Runtime().evaluate(network().predict(1e308, 1), {})
    with pytest.raises(DSLValidationError, match="finite"):
        Runtime().evaluate(network().predict(True, 1), {})


def policy_plan():
    n = NeuralNetwork(
        ["same", "occupied", "threshold", "previous_moves"],
        [Dense(1, "sigmoid")],
        [{"weights": [[-1, 0.4, 0.1, -0.1]], "bias": [-0.2]}],
    )
    p = schelling(side=6, vacancies=4, policy=n, max_rounds=5).grid(cutoff=[0.4, 0.5])
    return replace(
        p,
        record={
            **p.record,
            "ids": Views("residents", "id"),
            "counts": Views("residents", "previous_moves"),
            "scores": Views("residents", "score"),
            "requests": Views("residents", "move"),
        },
    )


def test_policy_resident_memory_and_lottery():
    plan = policy_plan()
    rows = Simulation.from_json(plan.to_json()).run().rows["rounds"]
    for row in rows:
        board = {p: i for i, p in enumerate(row["residents"]) if p}
        if not row["round"]:
            counts = dict.fromkeys(board, 0)
        else:
            for p in board:
                counts[p] += int(board[p] != previous[p])
        assert row["counts"] == [counts[p] for p in row["ids"]]
        assert row["requests"] == [p > row["param.cutoff"] for p in row["scores"]]
        assert sum(row["requests"]) == row["unhappy"]
        previous = board
    assert rows[0]["unhappy"] > 4 and sum(rows[1]["counts"]) == 4
    with pytest.raises(ValueError, match="features"):
        schelling(policy=network())
    with pytest.raises(ValueError, match="single-output"):
        schelling(policy=vector_policy())
    with pytest.raises(ValueError, match="cutoff"):
        schelling(cutoff=0.4)


@native
def test_native_policy_histories():
    p = Simulation.from_json(policy_plan().to_json())
    py = p.run().rows
    rust = p.run(backend="rust").rows
    for table in ("runs", "rounds"):
        for a, b in zip(py[table], rust[table]):
            assert a.pop("scores") == pytest.approx(b.pop("scores"), abs=1e-14)
    assert py == rust


@native
def test_native_network_activations():
    n = NeuralNetwork(
        ["x"],
        [Dense(1, "tanh"), Dense(1)],
        [{"weights": [[2]], "bias": [-1]}, {"weights": [[3]], "bias": [2]}],
    )
    m = Machine(
        "Policies",
        {},
        {},
        {},
        {
            "binary": network().predict(1.1, -2),
            "many": vector_policy().predict(999),
            "scalar": n.predict(0.1),
            "zero": network().predict(0, 1000),
        },
    )
    with m.session(backend="rust") as s:
        result = s.render_view()
    assert result["binary"] == pytest.approx(network().forward(1.1, -2))
    assert result["many"] == pytest.approx(vector_policy().forward(999))
    assert result["scalar"] == pytest.approx(math.tanh(-0.8) * 3 + 2)
    assert result["zero"] == 0


def test_import_sklearn():
    mlp = pytest.importorskip("sklearn.neural_network")
    np = pytest.importorskip("numpy")
    x = np.array([[0, 0], [0, 1], [1, 0], [1, 1], [2, 3], [4, 1]])
    for target in [[0, 0, 1, 1, 1, 0], [0, 1, 2, 1, 2, 0]]:
        clf = mlp.MLPClassifier(
            hidden_layer_sizes=(3,), activation="tanh", solver="lbfgs", random_state=1
        ).fit(x, target)
        n = NeuralNetwork.from_sklearn(clf, inputs=["alpha", "beta"])
        predicted = clf.predict_proba(x)
        if len(clf.classes_) == 2:
            predicted = predicted[:, 1]
        np.testing.assert_allclose(
            [n.forward(*v) for v in x.tolist()], predicted, atol=1e-12
        )


def test_import_torch():
    torch = pytest.importorskip("torch")
    nn = torch.nn
    model = nn.Sequential(
        nn.Linear(2, 4, bias=False), nn.ReLU(), nn.Linear(4, 3), nn.Softmax(dim=-1)
    ).double()
    x = torch.tensor([[0.0, 1.0], [-1.0, 2.0]], dtype=torch.float64)
    n = NeuralNetwork.from_torch(model, inputs=["x", "y"])
    for features, expected in zip(x.tolist(), model(x).tolist()):
        assert n.forward(*features) == pytest.approx(expected, abs=1e-12)
    for layers in (
        nn.Sequential(nn.Dropout()),
        nn.Sequential(nn.ReLU()),
        nn.Sequential(nn.Linear(2, 3), nn.Softmax(dim=0)),
    ):
        with pytest.raises(ValueError):
            NeuralNetwork.from_torch(layers, inputs=["x", "y"])


def test_fitted_resident_policies_on_all_local_observations():
    from pathlib import Path

    folder = Path(__file__).resolve().parents[2] / "examples" / "neural_policies"
    observations = [(s, n) for n in range(9) for s in range(n + 1)]
    for target in ("requested", "moved"):
        policy = NeuralNetwork.from_json((folder / f"{target}.policy.json").read_text())
        resident = schelling(side=4, vacancies=2, policy=policy).machine("residents")
        with resident.session() as person:
            person.execute(
                "initialize", {"id": "a", "group": "A", "threshold": 0.4, "cutoff": 0.5}
            )
            for same, occupied in observations:
                neighbors = (
                    ["A"] * same + ["B"] * (occupied - same) + [""] * (8 - occupied)
                )
                person.execute("decide", {"neighbors": neighbors})
                view = person.render_view()
                assert view["score"] == policy.forward(same, occupied)
                assert view["move"] == (target == "requested" and same < 0.4 * occupied)


def test_hidden_layers_preserve_matrix_shapes_and_inputs():
    widths = [4, 16, 8, 1]
    n = NeuralNetwork(
        ["same", "occupied", "threshold", "previous_moves"],
        [Dense(16, "relu"), Dense(8, "relu"), Dense(1, "sigmoid")],
        [
            {
                "weights": [[1 / width] * width for _ in range(units)],
                "bias": [0] * units,
            }
            for width, units in zip(widths, widths[1:])
        ],
    )
    assert n.forward(1, 2, 0, 1) == pytest.approx(1 / (1 + math.exp(-1)))
    spec = scoring_machine(n)
    spec.validate()
    assert spec.to_json().count("neural_network") == 1
    bad = n.to_dict()
    bad["layers"][1]["weights"][2].pop()
    with pytest.raises(ValueError, match="16 weights"):
        NeuralNetwork.from_dict(bad)
