"""Codex can draft, review, revise and run an experiment without a designer job."""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.sharedstate import CausalStudy, FittedSCM, SCM, Simulation


def invoke(*args, exit_code=0):
    result = CliRunner().invoke(app, list(args))
    assert result.exit_code == exit_code, (result.output, result.exception)
    doc = json.loads(result.output)
    if exit_code:
        assert doc["status"] == "error"
        return doc["error"]
    assert doc["status"] == "ok" and not doc["warnings"]
    return doc["data"]


@pytest.fixture
def draft(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def step(command, *args, **kwargs):
        return invoke("causal", command, "trial.json", *args, **kwargs)

    initial = step("init", "--hypothesis", "A subsidy increases the first gift.")
    assert not initial["ready"]
    assert {i["code"] for i in initial["issues"]} == {
        "MISSING_DECISION",
        "MISSING_TREATMENT",
    }
    step(
        "treatment",
        "subsidy",
        "--levels",
        "0,1,2,3",
        "--description",
        "Private subsidy",
    )
    return step


def first(draft):
    return draft(
        "decision",
        "gift",
        "--actor",
        "donor",
        "--question",
        "Choose a gift.",
        "--description",
        "First gift",
        "--observe",
        "subsidy",
        "--option",
        "Small",
        "1",
        "--option",
        "Large",
        "2",
    )


def both(draft):
    first(draft)
    draft("path", "subsidy", "gift", "--sign", "positive")
    return draft(
        "decision",
        "reply",
        "--actor",
        "peer",
        "--question",
        "Would you give?",
        "--description",
        "Donated",
        "--observe",
        "gift",
        "--option",
        "No",
        "0",
        "--option",
        "Yes",
        "1",
        "--parent",
        "gift",
        "unknown",
    )


def test_stepwise_review_and_visibility(draft, monkeypatch):
    from edsl.sharedstate.simulation.decisions import Decisions

    monkeypatch.setattr(
        Decisions, "_infer", lambda *a, **kw: pytest.fail("unexpected inference")
    )
    assert "causal" in invoke()["commands"]
    assert "path" in invoke("causal")["commands"]
    assert first(draft)["issues"] == [{"code": "MISSING_PARENT", "decision": "gift"}]
    assert draft("preview", "--set", "subsidy", "3")["steps"][0]["visible"] == {
        "subsidy": 3
    }
    assert draft("validate", exit_code=5)["code"] == "INCOMPLETE_STUDY"
    draft("plan", "--model", "test", "-o", "bad.json", exit_code=5)
    assert not Path("bad.json").exists()
    info = both(draft)
    assert info["ready"] and info["runs"] == 4 and info["participant_decisions"] == 8
    assert (
        draft("show")["design"]
        == CausalStudy.from_json(Path("trial.json").read_text()).to_dict()
    )
    draft(
        "validate",
        "--expect-visible",
        "gift",
        "subsidy",
        "--expect-visible",
        "reply",
        "gift",
        "--expect-runs",
        "4",
        "--scm",
        "graph.json",
    )
    assert SCM.from_json(Path("graph.json").read_text()).paths["reply"] == {
        "gift": "unknown"
    }
    draft("validate", "--expect-visible", "reply", "subsidy", exit_code=5)
    draft("validate", "--expect-runs", "2", exit_code=5)
    case = draft("preview", "--set", "subsidy", "3", "--set", "gift", "2")
    assert case["defaulted"] == ["reply"]
    assert "Private subsidy = 3" in case["steps"][0]["question"]
    peer = case["steps"][1]
    assert peer["visible"] == {"gift": 2}
    assert "First gift = 2" in peer["question"] and "subsidy" not in peer["question"]
    draft("preview", "--set", "gift", "9", exit_code=5)
    draft("plan", "--model", "test", "-o", "checked.json")


def test_invalid_edits_preserve_previous_file(draft):
    both(draft)
    old = Path("trial.json").read_bytes()
    for cmd in [
        ("init", "--hypothesis", "oops"),
        ("decision", "gift", "--observe", "reply"),
        ("decision", "reply", "--question", "Tell me {{ subsidy }}"),
        ("decision", "gift", "--option", "a", "1", "--option", "a", "2"),
        ("path", "subsidy", "reply", "--sign", "positive"),
        ("treatment", "subsidy", "--levels", "1,1"),
        ("remove", "gift"),
        ("intervene", "reply", "-o", "bad.json"),
    ]:
        draft(*cmd, exit_code=1 if cmd[0] == "init" else 5)
        assert Path("trial.json").read_bytes() == old
    assert not Path("bad.json").exists()
    draft("decision", "gift", "--question", "A new question", "-o", "changed.json")
    assert Path("trial.json").read_bytes() == old
    assert (
        invoke("causal", "show", "changed.json")["design"]["decisions"][0]["question"]
        == "A new question"
    )
    assert not draft("path", "gift", "reply", "--sign", "omit")["ready"]
    assert draft("remove", "reply")["ready"]


def test_role_models_intervention_run_and_fit(draft):
    both(draft)

    def spec(v):
        return json.dumps({"model": "test", "parameters": {"canned_response": str(v)}})

    draft(
        "plan",
        "--role-model",
        "donor",
        spec(2),
        "--role-model",
        "peer",
        spec(1),
        "-o",
        "plan.json",
    )
    plan = Simulation.from_json(Path("plan.json").read_text())
    assert len(plan.schedule) == 2
    assert (
        invoke("state", "run-plan", "plan.json", "-o", "results.json")["decisions"] == 8
    )
    draft("fit", "results.json", "-o", "strict.json", exit_code=5)
    assert not Path("strict.json").exists()
    fit = draft("fit", "results.json", "--allow-partial", "-o", "fit.json")
    assert "reply" in fit["issues"] and len(fit["effects"]) == 2
    assert FittedSCM.from_json(Path("fit.json").read_text()).n == 4
    assigned = draft("intervene", "gift", "--levels", "1,2,3,4", "-o", "assigned.json")
    assert assigned["treatments"] == ["gift"] and assigned["decisions"] == ["reply"]
    assert assigned["participant_decisions"] == 4
    assert invoke(
        "causal", "validate", "assigned.json", "--expect-visible", "reply", "gift"
    )["ready"]


def test_measure_simulation_without_model_calls(tmp_path, monkeypatch):
    from edsl.sharedstate.simulation.decisions import Decisions

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Decisions, "_infer", lambda *a, **kw: pytest.fail("inference"))

    def step(command, *args, **kwargs):
        return invoke("causal", command, "supply.json", *args, **kwargs)

    step("init", "--hypothesis", "More sellers increase quantity and lower price.")
    step("treatment", "sellers", "--levels", "25,50,100,200")
    first_output = step("outcome", "quantity", "--description", "Units traded")
    assert {"code": "MISSING_PARENT", "outcome": "quantity"} in first_output["issues"]
    step("path", "sellers", "quantity", "--sign", "positive")
    step("outcome", "price", "--parent", "sellers", "negative")
    info = step("validate", "--expect-runs", "4", "--scm", "model.json")
    assert info["outcomes"] == ["quantity", "price"]
    assert not info["decisions"] and info["participant_decisions"] == 0
    study = CausalStudy.from_json(Path("supply.json").read_text())
    assert study.scm == SCM.from_json(Path("model.json").read_text())
    assert step("show")["design"] == study.to_dict()
    invoke("state", "plan", "--example", "double_auction", "-o", "auction.json")
    source = Path("auction.json").read_bytes()
    step("bind", "auction.json", "--expect-runs", "3", exit_code=5)
    assert not Path("supply.plan.json").exists()
    output = step("bind", "auction.json", "--repetitions", "2", "--expect-runs", "8")
    assert output["runs"] == 8 and output["cells"] == 4
    assert Path("auction.json").read_bytes() == source
    bound = Path("supply.plan.json").read_bytes()
    step("bind", "auction.json", exit_code=1)
    assert Path("supply.plan.json").read_bytes() == bound
    invoke("state", "run-plan", "supply.plan.json", "-o", "runs.json")
    fitted = step("fit", "runs.json", "--cells", "-o", "fit.json")
    assert fitted["covariance"] == "CR1 by seed"
    assert len(fitted["cells"]) == 4 and all(c["runs"] == 2 for c in fitted["cells"])
    assert fitted["effects"][0]["estimate"] > 0
    assert fitted["effects"][1]["estimate"] < 0
    # A false prediction must never change the simulation machinery.
    step("path", "sellers", "price", "--sign", "positive")
    step("bind", "auction.json", "--repetitions", "2", "-o", "opposite.json")
    assert Path("opposite.json").read_bytes() == bound
    step("preview", exit_code=5)
    step("plan", "--model", "test", "-o", "bad.json", exit_code=5)
    assert not Path("bad.json").exists()


def test_outcome_draft_errors_and_edits(draft):
    draft("outcome", "orders", "--parent", "subsidy", "positive")
    draft("outcome", "price", "--parent", "orders", "unknown")
    old = Path("trial.json").read_bytes()
    for cmd in [
        ("outcome", "subsidy"),
        ("path", "price", "orders", "--sign", "negative"),
        ("path", "missing", "price", "--sign", "positive"),
        ("path", "price", "price", "--sign", "positive"),
        ("remove", "orders"),
        ("decision", "fake"),
    ]:
        draft(*cmd, exit_code=5)
        assert Path("trial.json").read_bytes() == old
    invoke("state", "plan", "--example", "posted_price", "-o", "other.json")
    assert "Unbound" in draft("bind", "other.json", exit_code=5)["message"]
    assert not Path("trial.plan.json").exists()
    assert not draft("path", "orders", "price", "--sign", "omit")["ready"]
    assert draft("remove", "price")["ready"]


def test_compare_saved_experiments(draft):
    from edsl.sharedstate import CausalComparison, SimulationResults

    draft("outcome", "gift", "--parent", "subsidy", "positive")
    for name, rate in (("left", 1), ("right", -1)):
        rows = [
            {"param.subsidy": x, "seed": s, "gift": s + x * rate, "rejections": 0}
            for x in range(4)
            for s in (1, 2)
        ]
        Path(name).write_text(
            SimulationResults(dict(runs=rows, events=[], rounds=[])).to_json()
        )
    args = [
        "--runs",
        "L",
        "left",
        "--runs",
        "R",
        "right",
        "--treatment",
        "subsidy",
        "--baseline",
        "1",
    ]
    info = draft("compare", *args, "--patterns", "-o", "output.json")
    assert info["seeds"] == 2 and info["reference"] == "L"
    assert info["summary"][-1]["difference"] == -4
    comp = CausalComparison.from_json(Path("output.json").read_text())
    assert info["summary"] == comp.summary.to_dicts()
    assert info["patterns"] == comp.patterns.to_dicts()
    draft("compare", *args, "-o", "output.html")
    assert Path("output.html").read_text() == comp.html()
    draft("compare", *args, "--runs", "L", "right", "-o", "bad.json", exit_code=5)
    assert not Path("bad.json").exists()
    draft("compare", *args, "-o", "output.json", exit_code=1)
