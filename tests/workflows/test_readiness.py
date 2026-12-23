"""Human arrival gates are portable data and cannot start gameplay clocks early."""

import json
from datetime import datetime, timedelta, timezone

import pytest
from click.testing import CliRunner

from edsl import Agent, QuestionNumerical
from edsl.__main__ import app
from edsl.workflows import ExecutionPlan, Workflow, WorkflowExperiment, human, llm, role
from edsl.workflows.definition import ExpressionCondition, WorkflowExpression
from edsl.workflows.live import LiveWorkflow
from edsl.workflows.readiness import add_readiness


def experiment(*, separate=False):
    workflow = Workflow("Arrival before timed play")
    survey = QuestionNumerical(
        question_name="choice",
        question_text="Choose 0 to 10.",
        min_value=0,
        max_value=10,
    ).to_survey()
    timed = workflow.step(
        "timed",
        survey,
        metadata={
            "deadline": {
                "version": 1,
                "seconds": 30,
                "on_expiry": "answer",
                "answers": {"choice": 0},
            }
        },
    )
    workflow.step("feedback", survey, after_settled=timed)
    workflow.step(
        "conditional-root",
        survey,
        when=ExpressionCondition(WorkflowExpression("literal", (False,))),
    )
    plan = ExecutionPlan()
    for human_role in ["a", "b"] if separate else ["human"]:
        plan = plan.bind(role(human_role), human())
    plan = plan.bind(role("ai"), llm(model="test", service="test"))
    return WorkflowExperiment(
        workflow.compile(),
        [],
        [
            Agent(name="a", traits={"role": "a" if separate else "human"}),
            Agent(name="b", traits={"role": "b" if separate else "human"}),
            Agent(name="c", traits={"role": "ai"}),
        ],
        plan,
        metadata={"study": {"treatment": "unchanged"}},
    )


@pytest.mark.parametrize("separate", [False, True])
def test_all_humans_must_arrive_before_models_forms_and_timers(
    tmp_path, monkeypatch, separate
):
    clock = [datetime(2026, 12, 1, tzinfo=timezone.utc)]  # noqa: UP017 -- Python 3.10
    monkeypatch.setattr("edsl.workflows.store._now", lambda: clock[0].isoformat())
    source = experiment(separate=separate)
    original = source.to_dict()
    gated, receipt = add_readiness(source)
    assert source.to_dict() == original
    assert receipt["human_count"] == 2
    assert receipt["gated_roots"] == ["timed", "conditional-root"]
    assert [name for row in receipt["ready_steps"] for name in row["participants"]] == [
        "a",
        "b",
    ]
    assert (
        gated.workflow.step("feedback").to_dict()
        == source.workflow.step("feedback").to_dict()
    )
    for key in ["states", "agents", "execution_plan", "metadata"]:
        assert gated.to_dict()[key] == original[key]
    # A serialized round trip uses the ordinary reader and runtime.
    gated = WorkflowExperiment.from_dict(json.loads(json.dumps(gated.to_dict())))
    run = LiveWorkflow(gated, tmp_path)
    try:
        assert not run.snapshot("c")["items"]
        assert all(
            item["status"] == "blocked"
            for item in run.store.items(run.instance_id)
            if item["step_name"] in {s.name for s in source.workflow.steps}
        )
        clock[0] += timedelta(hours=2)
        assert not run.coordinator.advance_time(run.instance_id)
        first = run.snapshot("a")["items"][0]
        assert first["questions"][0]["question_options"] == ["Ready"]
        with pytest.raises(ValueError):
            run.submit("a", first["id"], {"ready": "Not ready"})
        run.submit("a", first["id"], {"ready": "Ready"})
        assert not run.snapshot("a")["items"]
        assert not run.snapshot("c")["items"]
        clock[0] += timedelta(hours=1)
        assert not run.coordinator.advance_time(run.instance_id)
        run.close()
        run = LiveWorkflow(gated, tmp_path, resume=True)
        assert not run.snapshot("c")["items"]
        second = run.snapshot("b")["items"][0]
        run.submit("b", second["id"], {"ready": "Ready"})
        opened = [run.snapshot(name)["items"][0] for name in ["a", "b", "c"]]
        assert {item["step"] for item in opened} == {"timed"}
        expected = (clock[0] + timedelta(seconds=30)).isoformat()
        assert {item["deadline"]["due_at"] for item in opened} == {expected}
        run.submit("a", first["id"], {"ready": "Ready"})
        assert run.snapshot("a")["items"][0]["deadline"]["due_at"] == expected
        clock[0] += timedelta(seconds=30)
        run._expire_deadlines()
        for name in ["a", "b", "c"]:
            assert run.snapshot(name)["items"][0]["step"] == "feedback"
        items = list(run.store.items(run.instance_id))
        assert all(
            i["status"] == "skipped"
            for i in items
            if i["step_name"] == "conditional-root"
        )
    finally:
        run.close()


def test_cli_saves_a_new_definition_and_reports_assignments(tmp_path):
    path, output = tmp_path / "original.json", tmp_path / "ready.json"
    experiment().save(path)
    original = path.read_bytes()
    command = [
        "orchestration",
        "add-readiness",
        "--file",
        str(path),
        "--name",
        "arrival",
        "--text",
        "Read the rules, then select Ready.",
        "--output",
        str(output),
    ]
    result = CliRunner().invoke(app, command)
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)
    assert receipt["status"] == "ok" and receipt["warnings"] == []
    assert receipt["data"]["ready_steps"] == [
        {"step": "arrival", "participants": ["a", "b"]}
    ]
    assert receipt["data"]["model_calls"] == 0
    saved = WorkflowExperiment.from_dict(json.loads(output.read_text()))
    assert (
        saved.workflow.step("arrival").survey.questions[0].question_text
        == "Read the rules, then select Ready."
    )
    assert path.read_bytes() == original
    before = output.read_bytes()
    repeated = CliRunner().invoke(app, command)
    assert repeated.exit_code == 2
    assert output.read_bytes() == before


def test_invalid_or_duplicate_readiness_never_writes_output(tmp_path):
    source = experiment()
    existing, _ = add_readiness(source)
    with pytest.raises(ValueError, match="already exist"):
        add_readiness(existing)
    automatic = source.to_dict()
    for binding in automatic["execution_plan"]["bindings"]:
        binding["executor"] = {
            "kind": "llm",
            "options": {"model": "test", "service": "test"},
        }
    source = WorkflowExperiment.from_dict(automatic)
    path, output = tmp_path / "automatic.json", tmp_path / "ready.json"
    source.save(path)
    result = CliRunner().invoke(
        app,
        [
            "orchestration",
            "add-readiness",
            "--file",
            str(path),
            "--output",
            str(output),
        ],
    )
    assert result.exit_code == 5
    assert "at least one human" in json.loads(result.output)["error"]["message"]
    assert not output.exists()


def test_readiness_is_available_to_local_construction_batches(tmp_path):
    from edsl.cli_commands.orchestration_author_batch import read_commands

    command = [
        "orchestration",
        "add-readiness",
        "--file",
        "input.json",
        "--output",
        "ready.json",
    ]
    path = tmp_path / "commands.jsonl"
    path.write_text(json.dumps(command) + "\n")
    assert read_commands(path) == [command]


def test_readiness_compiles_for_every_bundled_template():
    from edsl.workflows.templates import load_template, template_catalog

    for name in template_catalog():
        source = load_template(name).expand()
        updated, receipt = add_readiness(source, name="arrival")
        human_names = {
            agent.name
            for agent in source.agents
            if source.execution_plan.resolve(agent.traits).kind == "human"
        }
        assert human_names == {
            p for row in receipt["ready_steps"] for p in row["participants"]
        }, name
        assert receipt["human_count"] == len(human_names), name
        for step in source.workflow.steps:
            expected = step.to_dict()
            if step.name in receipt["gated_roots"]:
                expected["after"] = [row["step"] for row in receipt["ready_steps"]]
            assert updated.workflow.step(step.name).to_dict() == expected, name
