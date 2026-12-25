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
