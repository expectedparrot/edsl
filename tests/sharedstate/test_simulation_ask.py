"""Model decisions stay at schedule boundaries in both simulation engines."""

import json
import os
import subprocess
from dataclasses import replace

import pytest
from click.testing import CliRunner

from edsl import (
    Cache,
    Model,
    QuestionLinearScale,
    QuestionMultipleChoice,
    QuestionNumerical,
    Scenario,
)
from edsl.__main__ import app
from edsl.examples.shared_state.axelrod_ask import match, player
from edsl.runner import Runner
from edsl.sharedstate import (
    Ask,
    Call,
    Command,
    Each,
    Machine,
    Member,
    Parallel,
    Param,
    Population,
    Repeat,
    Simulation,
    SimulationResults,
    StateType,
    View,
    Views,
    When,
    arg,
    assign,
    field,
    state_field,
)


def scripted():
    return match(Model("test", canned_response="D"), turns=3)


def test_decision_round_trip_and_replay(monkeypatch):
    plan = scripted()
    restored = Simulation.from_json(plan.to_json())
    assert restored.to_dict() == plan.to_dict()
    records = restored.run()
    assert records.rows["events"] == []
    assert records.decisions.select("answer").to_list() == ["D"] * 3
    assert [d["scenario"] for d in records.rows["decisions"]] == [
        {"own": "", "other": ""},
        {"own": "D", "other": "C"},
        {"own": "DD", "other": "CD"},
    ]
    final = records.rows["runs"][0]
    assert (final["llm.points"], final["tft.points"]) == (7, 2)
    assert final["tft.history"] == "CDD"
    monkeypatch.setattr(
        Runner, "submit", lambda *a, **kw: pytest.fail("Inference during replay")
    )
    saved = SimulationResults.from_json(records.to_json())
    assert plan.run(replay=saved).rows == records.rows
    with pytest.raises(ValueError, match="Unused"):
        plan.run(max_rounds=2, replay=saved)
    with pytest.raises(ValueError, match="replay mismatch"):
        plan.run(max_rounds=4, replay=saved)
    with pytest.raises(ValueError, match="replay mismatch"):
        match(Model("test", canned_response="C"), turns=3).run(replay=saved)
    saved.rows["decisions"][0]["scenario"]["own"] = "tampered"
    with pytest.raises(ValueError, match="replay mismatch"):
        plan.run(replay=saved)


def population():
    q = QuestionNumerical(
        question_name="amount",
        question_text="Amount for {{ label }} in {{ market }} given {{ values }}?",
        include_comment=False,
    )
    number = StateType.number()
    machine = Machine(
        name="Counter",
        constants={},
        fields={"x": state_field(number, 0)},
        commands={
            "add": Command(
                {"amount": number}, (assign("x", field("x") + arg("amount")),)
            )
        },
        view={"x": field("x"), "positive": field("x") > 0},
    )
    ask = Ask(
        q.by(Model("test", canned_response="3")),
        then=Each("people", "add", {"amount": q.answer}),
        scenario={
            "label": Member("label"),
            "market": Param("market"),
            "values": Views("people", "x"),
        },
    )
    return Simulation(
        machines={
            "people": Population(machine, members=[{"label": "Lee"}, {"label": "Ari"}])
        },
        parameters={"market": "West"},
        setup=[ask],
        schedule=[When(View("people", "positive", 0), [Repeat(1, [ask])])],
        max_rounds=1,
        trace=True,
    )


def test_setup_population_and_numeric_validation():
    plan = Simulation.from_json(population().to_json())
    result = plan.run()
    assert result.rows["runs"][0]["people.x"] == [6, 6]
    rows = result.rows["decisions"]
    assert [(r["round"], r["index"]) for r in rows] == [(0, 0), (0, 1), (1, 0), (1, 1)]
    assert [r["scenario"]["label"] for r in rows] == ["Lee", "Ari"] * 2
    assert [r["scenario"]["values"] for r in rows] == [[0, 0], [0, 0], [3, 3], [3, 3]]
    assert all(r["answer"] == 3 for r in rows)


def test_invalid_decisions_fail_before_inference():
    job = QuestionMultipleChoice(
        question_name="q", question_text="{{ previous }}?", question_options=["C", "D"]
    )
    model = Model("test", canned_response="C")
    with pytest.raises(ValueError, match="plain question"):
        Ask(job.by(model).by(Scenario({"previous": "C"})), then=Call("p", "play"))
    with pytest.raises(ValueError, match="one question"):
        Ask(job.by([model, model]), then=Call("p", "play"))
    valid = Ask(
        job.by(model),
        scenario={"previous": View("p", "move")},
        then=Call("p", "play", {"action": job.answer}),
    )

    def build(*steps):
        return Simulation(machines={"p": player()}, schedule=list(steps), max_rounds=1)

    with pytest.raises(ValueError, match="Missing Ask scenario"):
        build(replace(valid, scenario={}))
    with pytest.raises(ValueError, match="Unknown view"):
        build(replace(valid, scenario={"previous": View("p", "private")}))
    with pytest.raises(ValueError, match="q.answer"):
        build(replace(valid, then=Call("p", "play", {"action": "C"})))
    with pytest.raises(ValueError, match="Invalid binding"):
        build(valid.then)
    with pytest.raises(ValueError, match="distinct targets"):
        build(Parallel([valid, valid]))
    wire = build(valid).to_dict()
    wire["schedule"][0]["then"]["inputs"]["action"]["args"] = ["wrong"]
    with pytest.raises(ValueError, match="q.answer"):
        Simulation.from_dict(wire)


def test_runner_validation_and_cache():
    with pytest.raises(RuntimeError, match="validation_error"):
        match(Model("test", canned_response="X"), turns=1).run()
    q = QuestionLinearScale(
        question_name="rating",
        question_text="Rate the option",
        question_options=[1, 2, 3],
        option_labels={1: "bad", 3: "good"},
        include_comment=False,
    )
    step = Ask(
        q.by(Model("test", canned_response="2")),
        then=Each("people", "add", {"amount": q.answer}),
    )
    plan = replace(population(), setup=[], parameters={}, schedule=[step])
    cache = Cache()
    r = Simulation.from_json(plan.to_json()).run(cache=cache)
    assert len(cache) == 1
    assert r.rows["runs"][0]["people.x"] == [2, 2]
    assert r.rows == plan.run(replay=r).rows


def test_runner_failure_has_decision_context(monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(Runner, "submit", fail)
    with pytest.raises(
        RuntimeError,
        match=r"Ask move at run 0 round 1 step 1 llm.*provider unavailable",
    ):
        scripted().run()


def test_cli_offline_replay(tmp_path, monkeypatch):
    plan = scripted()
    path = tmp_path / "plan.json"
    path.write_text(plan.to_json())
    saved = tmp_path / "decisions.json"
    saved.write_text(plan.run().to_json())
    output = tmp_path / "replayed.json"
    monkeypatch.setattr(
        Runner, "submit", lambda *a, **kw: pytest.fail("Inference during replay")
    )
    out = CliRunner().invoke(
        app, ["state", "run-plan", str(path), "--replay", str(saved), "-o", str(output)]
    )
    assert out.exit_code == 0, out.output
    receipt = json.loads(out.output)
    assert receipt["status"] == "ok" and not receipt["warnings"]
    assert receipt["data"]["decisions"] == 3
    assert json.loads(output.read_text()) == json.loads(saved.read_text())


@pytest.mark.skipif(os.getenv("EDSL_TEST_RUST") != "1", reason="Optional native builds")
@pytest.mark.parametrize("example", [scripted, population])
def test_compiled_ask_and_cross_backend_replay(example, tmp_path):
    plan = Simulation.from_json(example().to_json())
    compiler = plan.compile()
    binary = compiler.build(tmp_path / "simulation")
    raw = subprocess.run([binary], capture_output=True, text=True, timeout=5)
    assert raw.returncode != 0 and "EDSL host" in raw.stderr
    native = compiler.run()
    reference = plan.run()
    assert native.rows == reference.rows
    assert plan.run(replay=native).rows == native.rows
    assert compiler.run(replay=reference).rows == reference.rows
    reference.rows["decisions"].clear()
    with pytest.raises(ValueError, match="replay mismatch"):
        compiler.run(replay=reference)


def test_ask_requires_serial_host():
    compiled = scripted().compile()
    with pytest.raises(ValueError, match="Ask"):
        with compiled.worker():
            pytest.fail("Started worker without host")
    with pytest.raises(ValueError, match="Ask"):
        compiled.run(workers=2)
    with pytest.raises(ValueError, match="Ask"):
        compiled.run(columns=True)
