"""Authoring commands compile native workflows, not game-specific callbacks."""

import json
import click
import pytest
from click.testing import CliRunner
from edsl import QuestionMultipleChoice, QuestionFreeText, Survey
from edsl.cli_commands.orchestration_author import register_author_commands


@pytest.fixture
def cli(tmp_path):
    group = click.Group()
    register_author_commands(group)
    runner = CliRunner()

    def invoke(*args, ok=True):
        result = runner.invoke(group, ["author", *map(str, args)])
        receipt = json.loads(result.output)
        assert (result.exit_code == 0) == ok, result.output
        assert receipt["status"] == ("ok" if ok else "error")
        return receipt

    return invoke


def assemble(cli, tmp_path):
    draft = tmp_path / "draft.json"
    cli("init", "--name", "Coordination", "--output", draft)
    for name in ["P1", "P2"]:
        cli(
            "participant",
            draft,
            "--name",
            name,
            "--instruction",
            "Maximize your own points.",
        )
    surveys = [
        Survey(
            [
                QuestionMultipleChoice(
                    question_name="action",
                    question_text="Choose.",
                    question_options=["A", "B"],
                ),
                QuestionFreeText(
                    question_name="message", question_text="Optional note."
                ),
            ]
        ),
        Survey(
            [
                QuestionMultipleChoice(
                    question_name="action",
                    question_text="Prior action {{ prior }}. Note {{ note }}.",
                    question_options=["A", "B"],
                )
            ]
        ),
        Survey(
            [
                QuestionMultipleChoice(
                    question_name="acknowledge",
                    question_text="Earned {{ workflow.derived['outcome']['payoffs'][participant.name] }}",
                    question_options=["Continue"],
                )
            ]
        ),
    ]
    for name, survey in zip(["commit", "reply", "feedback"], surveys):
        path = tmp_path / (name + ".json")
        path.write_text(json.dumps(survey.to_dict()))
        flags = (
            ["--participant", "P1", "--optional-text", "message"]
            if name == "commit"
            else (
                ["--participant", "P2", "--after", "commit"]
                if name == "reply"
                else ["--group", "group-1", "--after", "commit", "--after", "reply"]
            )
        )
        cli("step", draft, "--name", name, "--survey", path, *flags)
    for placeholder, source in [("prior", "action"), ("note", "message")]:
        cli(
            "bind-answer",
            draft,
            "--step",
            "reply",
            "--question",
            "action",
            "--placeholder",
            placeholder,
            "--source",
            "commit",
            "--source-question",
            source,
            "--empty-text",
            "No message sent",
        )
    cells = []
    for a, b, x, y in [
        ("A", "A", 3, 2),
        ("A", "B", 0, 0),
        ("B", "A", 0, 0),
        ("B", "B", 2, 3),
    ]:
        cells += ["--cell", a, b, x, y]
    cli(
        "matrix-round",
        draft,
        "--name",
        "outcome",
        "--commit",
        "commit",
        "--reply",
        "reply",
        "--feedback",
        "feedback",
        "--label",
        "Round 1",
        *cells
    )
    cli("guide", draft, "--paragraph", "One round. Player 1 commits first.")
    return draft


def test_compile_and_rehearse_without_models(cli, tmp_path):
    from edsl.workflows.experiment import WorkflowExperiment

    draft = assemble(cli, tmp_path)
    target = tmp_path / "experiment.json"
    cli("build", draft, "--output", target)
    exp = WorkflowExperiment.load(target)
    assert len(exp.workflow.steps) == 3
    assert exp.workflow.step("reply").after == ("commit",)
    assert exp.workflow.step("commit").metadata["optional_text_questions"] == [
        "message"
    ]
    for name, participant, answers in [
        ("commit", "P1", ["action=A", "message="]),
        ("reply", "P2", ["action=A"]),
        ("feedback", "P1", ["acknowledge=Continue"]),
        ("feedback", "P2", ["acknowledge=Continue"]),
    ]:
        flags = []
        for answer in answers:
            flags += ["--answer", answer]
        if name == "reply":
            flags += ["--expect-text", "No message sent"]
        if name == "feedback":
            flags += ["--expect-payoff", "outcome", 3 if participant == "P1" else 2]
        cli(
            "case-answer",
            draft,
            "--case",
            "blank-message",
            "--step",
            name,
            "--participant",
            participant,
            *flags
        )
    result = cli("rehearse", draft, "--output", tmp_path / "run")
    assert result["data"]["rehearsals"][0]["model_calls"] == 0
    original = target.read_bytes()
    cli("build", draft, "--output", target, ok=False)
    assert target.read_bytes() == original


def test_rejected_edit_does_not_modify_draft(cli, tmp_path):
    draft = assemble(cli, tmp_path)
    original = draft.read_bytes()
    cli(
        "bind-answer",
        draft,
        "--step",
        "reply",
        "--question",
        "action",
        "--placeholder",
        "absent",
        "--source",
        "commit",
        "--source-question",
        "message",
        ok=False,
    )
    assert draft.read_bytes() == original
    cli("participant", draft, "--name", "P1", "--instruction", "duplicate", ok=False)
    assert draft.read_bytes() == original
    cli(
        "case-answer",
        draft,
        "--case",
        "bad",
        "--step",
        "reply",
        "--participant",
        "P2",
        "--answer",
        "action=not-an-option",
        ok=False,
    )
    assert draft.read_bytes() == original


def test_build_rejects_incomplete_and_unbound_input(cli, tmp_path):
    draft = tmp_path / "draft.json"
    cli("init", "--name", "Incomplete", "--output", draft)
    target = tmp_path / "experiment.json"
    cli("build", draft, "--output", target, ok=False)
    assert not target.exists()


def test_compile_rejects_unbound_placeholder_and_missing_dependency(cli, tmp_path):
    draft = assemble(cli, tmp_path)
    original = json.loads(draft.read_text())
    invalid = json.loads(draft.read_text())
    invalid["steps"][1]["survey"]["questions"][0][
        "question_text"
    ] = "{{ missing_binding }}"
    draft.write_text(json.dumps(invalid))
    target = tmp_path / "bad.json"
    result = cli("build", draft, "--output", target, ok=False)
    assert "Unbound" in result["error"]["message"]
    assert not target.exists()
    original["steps"][1]["after"] = []
    draft.write_text(json.dumps(original))
    result = cli("build", draft, "--output", target, ok=False)
    assert "dependencies" in result["error"]["message"]
    assert not target.exists()


def test_participant_literal_answers_compile_without_model_configuration(cli, tmp_path):
    from edsl import QuestionNumerical
    from edsl.workflows import WorkflowExperiment

    draft = tmp_path / "literal.json"
    cli("init", "--name", "Literal partner", "--output", draft)
    cli(
        "participant",
        draft,
        "--name",
        "Settler",
        "--instruction",
        "Apply the declared response.",
        "--scripted-answer",
        'settle="Settle"',
        "--scripted-answer",
        "amount=2",
    )
    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name="settle",
                question_text="Settle?",
                question_options=["Settle"],
            ),
            QuestionNumerical(
                question_name="amount", question_text="Amount", min_value=0, max_value=5
            ),
        ]
    )
    path = tmp_path / "survey.json"
    path.write_text(json.dumps(survey.to_dict()))
    cli("step", draft, "--name", "settle", "--participant", "Settler", "--survey", path)
    output = tmp_path / "experiment.json"
    cli("build", draft, "--output", output)
    experiment = WorkflowExperiment.load(output)
    executor = experiment.execution_plan.resolve(experiment.agents[0].traits)
    assert executor.to_dict() == {
        "kind": "scripted",
        "options": {"answers": {"settle": "Settle", "amount": 2}},
    }


@pytest.mark.parametrize(
    "flags",
    [
        ["--scripted-answer", "q=1", "--scripted-answer", "q=2"],
        ["--scripted-answer", "missing-separator"],
        ["--scripted-answer", "q=not-json"],
        ["--scripted-answer", "q=NaN"],
        ["--scripted-answer", "q=1", "--model", "test", "--service", "test"],
    ],
)
def test_invalid_literal_participant_does_not_change_draft(cli, tmp_path, flags):
    draft = tmp_path / "draft.json"
    cli("init", "--name", "Literal partner", "--output", draft)
    before = draft.read_bytes()
    cli(
        "participant",
        draft,
        "--name",
        "S",
        "--instruction",
        "Apply a response.",
        *flags,
        ok=False,
    )
    assert draft.read_bytes() == before
