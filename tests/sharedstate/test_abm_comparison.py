"""Check the comparison declarations on tiny, inspectable populations."""

import json
import math
import os
import subprocess
from dataclasses import replace

import pytest

from edsl.sharedstate import Runtime, Simulation
from examples.abm_comparison import flocking, schelling, wolf_sheep

CASES = [
    (schelling, (4, 10, 1, 3)),
    (flocking, (10, 8, 4.0)),
    (wolf_sheep, (5, 6, 3, 3, 0.5, 0.2)),
]


def compare(actual, expected):
    if isinstance(expected, dict):
        assert actual.keys() == expected.keys()
        for key in expected:
            compare(actual[key], expected[key])
    elif isinstance(expected, list):
        for a, b in zip(actual, expected, strict=True):
            compare(a, b)
    elif isinstance(expected, float):
        assert actual == pytest.approx(expected, abs=1e-11, rel=1e-11)
    else:
        assert actual == expected


@pytest.mark.parametrize("builder,settings", CASES)
@pytest.mark.parametrize("protocol", ["sha256", "splitmix64"])
def test_typed_histories(builder, settings, protocol):
    plan = replace(
        builder(settings=settings, protocol=protocol), history=True, max_rounds=4
    )
    restored = Simulation.from_json(plan.to_json())
    compiled = restored.compile(optimize=True)
    assert compiled.is_typed
    expected = plan.run(seed=71).rows
    assert len(expected["rounds"]) == 5
    assert expected["runs"][0]["rejections"] == 0
    if os.getenv("EDSL_TEST_RUST") == "1":
        binary = compiled.build()
        actual = json.loads(
            subprocess.check_output([binary, "--require-typed", "--seed", "71"])
        )
        compare(actual, expected)
        assert (
            subprocess.run([binary, "--seed", "-1"], capture_output=True).returncode
            != 0
        )


@pytest.mark.parametrize("threshold,stay", [(0, True), (9, False)])
def test_residents_move_only_below_threshold(threshold, stay):
    p = schelling(settings=(4, 10, 1, threshold))
    before, after = p.run(max_rounds=1, history=True).rows["rounds"]
    assert set(after["residents"]) == set(before["residents"])
    for k, a in after["residents"].items():
        assert a["happy"] is stay
        assert (a["site"] == before["residents"][k]["site"]) is stay
    assert (
        len(
            set(after["vacancies"].values())
            | {a["site"] for a in after["residents"].values()}
        )
        == 16
    )


def test_periodic_steering():
    plan = flocking(settings=(10, 2, 2.0))
    m = plan.machine("world")
    birds = plan.run(max_rounds=1, history=True).rows["rounds"][0]["birds"]
    birds["0"].update(x=0.25, y=4.0, dx=0.0, dy=1.0)
    birds["1"].update(x=9.75, y=4.0, dx=0.0, dy=1.0)
    with Runtime().session(m, state={"birds": birds, "next_id": 2}) as session:
        session.execute("fly", {"id": "0"})
        bird = session.render_view()["birds"]["0"]
    dx = -0.5 * (0.03 - 0.015)
    assert bird["dx"] == pytest.approx(dx / math.hypot(dx, 1.05))
    assert bird["x"] == pytest.approx(0.25 + bird["dx"])


def test_grass_countdown_without_animals():
    p = wolf_sheep(settings=(4, 0, 0, 3, 0.0, 0.0))
    rows = p.run(max_rounds=3, history=True).rows["rounds"]
    grass = [r["grass"] for r in rows]
    assert grass == sorted(grass)
    assert grass[0] < grass[-1] == 16


def test_benchmark_reference_checks_seed_set_and_result_bytes(tmp_path, monkeypatch):
    from examples.abm_comparison import __main__ as runner

    plan = schelling(settings=(4, 10, 1, 3))
    monkeypatch.setitem(runner.MODELS, "Schelling", lambda *a, **kw: plan)
    monkeypatch.setattr(runner, "validate", lambda *args: None)
    monkeypatch.setattr(type(plan.compile()), "build", lambda self: "test-runner")

    def trial(args, **kwargs):
        seed = int(args[-1])
        row = dict(seed=seed, round=plan.max_rounds, rejections=0, score=seed * 2)
        result = json.dumps(dict(runs=[row], rounds=[], events=[])).encode()
        return subprocess.CompletedProcess(args, 0, stdout=result, stderr=b"0.012")

    monkeypatch.setattr(subprocess, "run", trial)
    ref = tmp_path / "ref"
    out = tmp_path / "out"
    runner.measure("Schelling", False, [3, 7], ref, "sha256")
    assert runner.measure("Schelling", False, [7, 3], out, "sha256", ref)["ms"] == 12
    with pytest.raises(ValueError, match="seed set"):
        runner.measure("Schelling", False, [3], out, "sha256", ref)
    path = ref / "Schelling-small" / "samples.json"
    samples = json.loads(path.read_text())
    samples[0]["result_sha256"] = "0" * 64
    path.write_text(json.dumps(samples))
    with pytest.raises(ValueError, match="mismatch for Schelling-small, seed 3"):
        runner.measure("Schelling", False, [3, 7], out, "sha256", ref)
