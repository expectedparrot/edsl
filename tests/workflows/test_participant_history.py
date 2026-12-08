"""Serializable participant memory, information boundaries and durable renders."""

import json
from dataclasses import replace

import pytest
from click.testing import CliRunner

from edsl import Agent, QuestionFreeText, QuestionNumerical, Survey
from edsl.__main__ import app
from edsl.workflows import (
    ExecutionPlan,
    HumanWorkflow,
    ParticipantHistory,
    SQLiteWorkflowStore,
    Workflow,
    WorkflowExperiment,
    human,
    llm,
    role,
)
from edsl.workflows.live import LiveWorkflow
from edsl.workflows.live_example import public_goods_experiment


def experiment_with_history():
    workflow = Workflow("Private recall")
    source = workflow.step(
        "experience",
        Survey(
            [
                QuestionFreeText(
                    question_name="selected",
                    question_text="Your feedback: {{ participant.name }}.",
                ),
                QuestionFreeText(
                    question_name="unselected",
                    question_text="Private unselected question",
                ),
            ]
        ),
        visible_to=role("nobody"),
    )
    workflow.step(
        "decision",
        Survey(
            [
                QuestionNumerical(
                    question_name="amount",
                    question_text="Choose 0 to 10",
                    min_value=0,
                    max_value=10,
                )
            ]
        ),
        after=source,
        participant_history=[ParticipantHistory("experience", ("selected",))],
    )
    return WorkflowExperiment(
        workflow.compile(),
        [],
        [
            Agent(name="Human", traits={"role": "human"}),
            Agent(name="AI", traits={"role": "ai"}),
        ],
        ExecutionPlan()
        .bind(role("human"), human())
        .bind(
            role("ai"),
            llm(model="test", service="test", parameters={"canned_response": "4"}),
        ),
    )


def ready(run, name):
    return run.snapshot(name)["items"][0]


def test_private_history_roundtrip_prompt_and_restart(tmp_path):
    experiment = experiment_with_history()
    path = tmp_path / "experiment.json"
    experiment.save(path)
    loaded = WorkflowExperiment.load(path)
    assert loaded.to_dict() == experiment.to_dict()
    run = LiveWorkflow(loaded, tmp_path / "run")
    try:
        for name in ["Human", "AI"]:
            run.submit(
                name,
                ready(run, name)["id"],
                {
                    "selected": f"{name}-ONLY {{{{ 7 * 7 }}}}",
                    "unselected": f"{name}-DO-NOT-INCLUDE",
                },
            )
        snapshots = {name: ready(run, name) for name in ["Human", "AI"]}
        for name, other in [("Human", "AI"), ("AI", "Human")]:
            text = snapshots[name]["questions"][0]["question_text"]
            assert f"Your feedback: {name}." in text
            assert f"{name}-ONLY" in text
            assert f"{other}-ONLY" not in text
            assert "DO-NOT-INCLUDE" not in text
            assert snapshots[name]["questions"][0]["display_text"] == "Choose 0 to 10"
            recalled = snapshots[name]["participant_history"]
            assert len(recalled) == 1
            assert recalled[0]["answer"] == f"{name}-ONLY {{{{ 7 * 7 }}}}"
            assert set(recalled[0]) <= {
                "question_text",
                "answer",
                "question_options",
                "response_source",
            }
            assert f"{other}-ONLY" not in json.dumps(recalled)
            assert "DO-NOT-INCLUDE" not in json.dumps(recalled)
            saved = run.store.rendered_item(snapshots[name]["id"])
            assert len(saved["participant_history"]) == 1
            assert (
                saved["participant_history"][0]["answer"]
                == f"{name}-ONLY {{{{ 7 * 7 }}}}"
            )
        tokens = run.tokens.copy()
    finally:
        run.close()
    restored = LiveWorkflow(loaded, tmp_path / "run", resume=True)
    try:
        assert restored.tokens == tokens
        assert ready(restored, "Human") == snapshots["Human"]
        assert ready(restored, "AI") == snapshots["AI"]
        assert restored.advance_automatic()
        results = json.loads(
            next((tmp_path / "run/results").glob("*.json")).read_text()
        )
        prompts = json.dumps(results["data"][0]["prompt"])
        assert "AI-ONLY" in prompts
        assert "{{ 7 * 7 }}" in prompts
        assert "Human-ONLY" not in prompts
        assert "DO-NOT-INCLUDE" not in prompts
        restored.submit("Human", snapshots["Human"]["id"], {"amount": 6})
        assert restored.store.instance_status("experiment") == "completed"
    finally:
        restored.close()
    receipt = CliRunner().invoke(
        app,
        [
            "orchestration",
            "check-item",
            str(tmp_path / "run"),
            "--step",
            "decision",
            "--participant",
            "Human",
            "--expect-text",
            "Human-ONLY",
            "--forbid-text",
            "AI-ONLY",
        ],
    )
    assert receipt.exit_code == 0, receipt.output
    assert (
        json.loads(receipt.output)["data"]["participant_history"][0]["answer"]
        == "Human-ONLY {{ 7 * 7 }}"
    )


@pytest.mark.parametrize(
    "history,error",
    [
        ([{"source_step": "decision", "questions": ["amount"]}], "ancestor"),
        ([{"source_step": "missing", "questions": ["selected"]}], "ancestor"),
        ([{"source_step": "experience", "questions": ["missing"]}], "unknown question"),
        ([{"source_step": "experience", "questions": []}], "explicit question"),
        (
            [
                {
                    "source_step": "experience",
                    "questions": ["selected"],
                    "participant": "AI",
                }
            ],
            "only source_step",
        ),
        ([{"source_step": "experience", "questions": ["selected"]}] * 2, "unique"),
    ],
)
def test_invalid_history_rejected_before_run(history, error):
    data = experiment_with_history().to_dict()
    data["workflow"]["steps"][1]["participant_history"] = history
    with pytest.raises(ValueError, match=error):
        WorkflowExperiment.from_dict(data)


def test_nonancestor_and_nonparticipant_do_not_leak(tmp_path):
    experiment = experiment_with_history()
    source, decision = experiment.workflow.steps
    with pytest.raises(ValueError, match="ancestor"):
        HumanWorkflow("Invalid", [source, replace(decision, after=())])
    # Only AI experiences the source; Human's recall must be empty.
    experiment = WorkflowExperiment(
        HumanWorkflow(
            "Absent source", [replace(source, assignee=role("ai")), decision]
        ),
        [],
        experiment.agents,
        experiment.execution_plan,
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        run.submit(
            "AI",
            ready(run, "AI")["id"],
            {"selected": "AI-SECRET", "unselected": "HIDDEN"},
        )
        human_item = ready(run, "Human")
        assert "AI-SECRET" not in json.dumps(human_item)
        assert run.store.rendered_item(human_item["id"])["participant_history"] == []
    finally:
        run.close()


def test_old_definitions_and_readonly_audit_remain_compatible(tmp_path):
    experiment = public_goods_experiment()
    original = experiment.to_dict()
    assert all(
        "participant_history" not in step for step in original["workflow"]["steps"]
    )
    assert WorkflowExperiment.from_dict(original).to_dict() == original
    run = LiveWorkflow(experiment, tmp_path / "run")
    run.close()
    import sqlite3

    with sqlite3.connect(tmp_path / "run/workflow.sqlite") as db:
        db.execute("DROP TABLE workflow_item_history")  # Simulate the previous schema.
    recorded = SQLiteWorkflowStore.read_recorded_item(
        tmp_path / "run/workflow.sqlite",
        "experiment",
        "group-1-contribute-1",
        "group-1-player-1",
    )
    assert recorded["participant_history"] == []
    restored = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    restored.close()


def test_cli_authors_mixed_experiment_and_edits_history(tmp_path):
    runner = CliRunner()
    path = tmp_path / "mixed.json"
    result = runner.invoke(
        app,
        [
            "orchestration",
            "demo",
            "--output",
            str(path),
            "--ai-players",
            "3",
            "--model",
            "test",
            "--service",
            "test",
            "--model-parameters",
            '{"canned_response":{"contribution":"4","acknowledge":"Continue"}}',
        ],
    )
    assert result.exit_code == 0, result.output
    experiment = WorkflowExperiment.load(path)
    assert [
        experiment.execution_plan.resolve(a.traits).kind for a in experiment.agents
    ] == ["human", "llm", "llm", "llm", "scripted"]
    assert experiment.workflow.step("group-1-contribute-2").participant_history == (
        ParticipantHistory("group-1-feedback-1", ("acknowledge",)),
    )
    cleared = tmp_path / "cleared.json"
    result = runner.invoke(
        app,
        [
            "orchestration",
            "set-history",
            "--file",
            str(path),
            "--step",
            "group-1-contribute-2",
            "--clear",
            "--output",
            str(cleared),
        ],
    )
    assert result.exit_code == 0, result.output
    assert (
        not WorkflowExperiment.load(cleared)
        .workflow.step("group-1-contribute-2")
        .participant_history
    )
    revised = tmp_path / "revised.json"
    result = runner.invoke(
        app,
        [
            "orchestration",
            "set-history",
            "--file",
            str(cleared),
            "--step",
            "group-1-contribute-2",
            "--source-step",
            "group-1-feedback-1",
            "--question",
            "acknowledge",
            "--output",
            str(revised),
        ],
    )
    assert result.exit_code == 0, result.output
    assert (
        WorkflowExperiment.load(revised).workflow.to_dict()
        == experiment.workflow.to_dict()
    )
    invalid = runner.invoke(
        app,
        [
            "orchestration",
            "demo",
            "--output",
            str(tmp_path / "invalid.json"),
            "--ai-players",
            "5",
        ],
    )
    assert invalid.exit_code != 0
    assert not (tmp_path / "invalid.json").exists()


@pytest.mark.parametrize(
    "policy,count", [("none", 0), ("previous-round", 1), ("all-rounds", 2)]
)
def test_group_and_round_history_selection(policy, count):
    experiment = public_goods_experiment(rounds=3, groups=2, history=policy)
    for group in (1, 2):
        history = experiment.workflow.step(
            f"group-{group}-contribute-3"
        ).participant_history
        assert len(history) == count
        assert all(h.source_step.startswith(f"group-{group}-") for h in history)


def test_history_and_render_are_atomic_and_immutable(tmp_path):
    store = SQLiteWorkflowStore(tmp_path / "workflow.sqlite")
    # An unserializable history must not leave a render without its audit record.
    with pytest.raises(TypeError):
        store.record_render(
            "item",
            survey={},
            shared_state={},
            state_versions={},
            participant_history=[{"answer": object()}],
        )
    assert store.rendered_item("item") is None
    saved = store.record_render(
        "item",
        survey={"first": True},
        shared_state={},
        state_versions={},
        participant_history=[{"answer": "first"}],
        question_stems={"q": "original"},
    )
    reopened = store.record_render(
        "item",
        survey={"different": True},
        shared_state={},
        state_versions={},
        participant_history=[{"answer": "different"}],
        question_stems={"q": "replaced"},
    )
    assert reopened == saved
    assert json.loads(
        store.rows("SELECT stems FROM workflow_item_stems WHERE work_item_id = 'item'")[
            0
        ]["stems"]
    ) == {"q": "original"}


def test_skipped_source_is_not_recalled(tmp_path):
    from edsl.workflows import chance

    workflow = Workflow("Optional experience")
    survey = Survey(
        [QuestionFreeText(question_name="note", question_text="Private note")]
    )
    source = workflow.step("optional", survey, when=chance(0, key="never"))
    workflow.step(
        "next",
        survey,
        after_settled=source,
        participant_history=[ParticipantHistory("optional", ("note",))],
    )
    experiment = WorkflowExperiment(
        workflow.compile(),
        [],
        [Agent(name="Human", traits={"role": "human"})],
        ExecutionPlan().bind(role("human"), human()),
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        next_item = ready(run, "Human")
        assert next_item["step"] == "next"
        assert run.store.rendered_item(next_item["id"])["participant_history"] == []
        assert "Your previous experience" not in json.dumps(next_item)
    finally:
        run.close()


def test_history_requires_explicit_format_version():
    data = experiment_with_history().to_dict()
    assert data["workflow"]["version"] == 4
    data["workflow"]["version"] = 2
    with pytest.raises(ValueError, match="version 4"):
        WorkflowExperiment.from_dict(data)


def test_group_history_uses_only_own_completed_feedback(tmp_path):
    experiment = public_goods_experiment(groups=2, history="previous-round")
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        for group, values in [(1, [1, 2, 3, 4]), (2, [6, 7, 8, 9])]:
            for player, value in enumerate(values, 1):
                name = f"group-{group}-player-{player}"
                run.submit(name, ready(run, name)["id"], {"contribution": value})
        while run.advance_automatic():
            pass
        for group in (1, 2):
            for player in range(1, 5):
                name = f"group-{group}-player-{player}"
                run.submit(name, ready(run, name)["id"], {"acknowledge": "Continue"})
        for group, values in [(1, [1, 2, 3, 4]), (2, [6, 7, 8, 9])]:
            for player, value in enumerate(values, 1):
                name = f"group-{group}-player-{player}"
                history = run.store.rendered_item(ready(run, name)["id"])[
                    "participant_history"
                ]
                assert len(history) == 1
                assert history[0]["source_step"] == f"group-{group}-feedback-1"
                assert f"Your contribution was {value}." in history[0]["question_text"]
                assert (
                    f"The group contributed {sum(values)} tokens"
                    in history[0]["question_text"]
                )
    finally:
        run.close()


def test_selected_history_does_not_recursively_copy_earlier_context(tmp_path):
    workflow = Workflow("Bounded explicit recall")
    previous = None
    for index in range(1, 9):
        previous = workflow.step(
            f"turn-{index}",
            Survey(
                [
                    QuestionFreeText(
                        question_name="reply", question_text=f"Original turn {index}."
                    )
                ]
            ),
            after=previous,
            participant_history=[
                ParticipantHistory(f"turn-{n}", ("reply",)) for n in range(1, index)
            ],
        )
    experiment = WorkflowExperiment(
        workflow.compile(),
        [],
        [Agent(name="person", traits={"role": "player"})],
        ExecutionPlan().bind(role("player"), human()),
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        for index in range(1, 9):
            task = ready(run, "person")
            saved = run.store.rendered_item(task["id"])
            assert [h["question_text"] for h in saved["participant_history"]] == [
                f"Original turn {n}." for n in range(1, index)
            ]
            assert len(task["questions"][0]["question_text"]) < 150 * index
            run.submit("person", task["id"], {"reply": f"answer {index}"})
    finally:
        run.close()


def test_legacy_render_without_separate_stems_remains_frozen_on_resume(tmp_path):
    import sqlite3

    workflow = Workflow("Legacy recall")
    previous = None
    for index in range(1, 4):
        previous = workflow.step(
            f"turn-{index}",
            Survey(
                [
                    QuestionFreeText(
                        question_name="reply", question_text=f"Question {index}"
                    )
                ]
            ),
            after=previous,
            participant_history=(
                [ParticipantHistory(f"turn-{index-1}", ("reply",))] if index > 1 else []
            ),
        )
    experiment = WorkflowExperiment(
        workflow.compile(),
        [],
        [Agent(name="person", traits={"role": "player"})],
        ExecutionPlan().bind(role("player"), human()),
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    run.submit("person", ready(run, "person")["id"], {"reply": "legacy answer"})
    saved = ready(run, "person")
    # Pre-stem runs cannot safely separate current text from literal history.
    # Their browser presentation falls back to the unchanged full prompt.
    saved.pop("participant_history", None)
    for question in saved["questions"]:
        question.pop("display_text", None)
    run.close()
    with sqlite3.connect(tmp_path / "run/workflow.sqlite") as db:
        db.execute("DROP TABLE workflow_item_stems")
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        assert ready(run, "person") == saved
        run.submit("person", saved["id"], {"reply": "second answer"})
        history = run.store.rendered_item(ready(run, "person")["id"])[
            "participant_history"
        ]
        # Legacy renders have no safely separable stem. Preserve their text,
        # including literal user content, rather than heuristically stripping it.
        assert history[0]["question_text"] == saved["questions"][0]["question_text"]
    finally:
        run.close()
