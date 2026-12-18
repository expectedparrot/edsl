"""The walkthrough is structural, offline and independent of game templates."""

import json
import click
import pytest
from click.testing import CliRunner
from edsl import Agent, QuestionFreeText, Survey
from edsl.workflows import Workflow, WorkflowExperiment, ExecutionPlan, human, role
from edsl.workflows.explain import explain_data, render_html
from edsl.workflows.live_example import public_goods_experiment
from edsl.workflows.templates import template_catalog, load_template


@pytest.mark.parametrize("name", template_catalog())
def test_every_bundled_template_can_be_explained_without_running(name):
    experiment = load_template(name).expand()
    original = experiment.to_dict()
    data = explain_data(experiment)
    report = render_html(experiment)
    assert len(data["steps"]) == len(experiment.workflow.steps)
    assert "Workflow map" in report and "Step walkthrough" in report
    assert "No model calls" in report
    assert experiment.to_dict() == original


def test_non_game_workflow_and_escaping():
    malicious = '</script><img src=x onerror="window.injected=true">'
    workflow = Workflow("Review " + malicious)
    step = workflow.step(
        "Review " + malicious,
        Survey([QuestionFreeText(question_name="review", question_text=malicious)]),
        assigned_to=role("reviewer"),
    )
    experiment = WorkflowExperiment(
        workflow.compile(),
        [],
        [Agent(name="Reviewer", traits={"role": "reviewer"})],
        ExecutionPlan().bind(role("reviewer"), human()),
    )
    data = explain_data(experiment)
    assert data["steps"][0]["assigned"] == ["Reviewer"]
    report = render_html(experiment)
    assert malicious not in report
    assert "&lt;img" in report
    assert "No workflow derived values" in report
    assert "No shared-state maps" in report


def test_shared_state_is_not_described_as_stateless():
    exp = public_goods_experiment()
    data = explain_data(exp)
    assert data["states"]
    assert any(s["reads"] for s in data["steps"])
    assert any(s["writes"] for s in data["steps"])
    report = render_html(exp)
    assert "No shared-state maps" not in report
    assert "Read declarations" in report and "Write declarations" in report


def test_history_counts_respect_assignment_and_are_upper_bounds():
    from edsl.workflows import ParticipantHistory

    workflow = Workflow("Recall by recipient")
    survey = Survey([QuestionFreeText(question_name="answer", question_text="Reply.")])
    first = workflow.step("first", survey, assigned_to=role("A"))
    second = workflow.step(
        "second",
        survey,
        assigned_to=role("B"),
        after=first,
        participant_history=[ParticipantHistory("first", ("answer",))],
    )
    workflow.step(
        "both",
        survey,
        after=second,
        participant_history=[
            ParticipantHistory("first", ("answer",)),
            ParticipantHistory("second", ("answer",)),
        ],
    )
    experiment = WorkflowExperiment(
        workflow.compile(),
        [],
        [
            Agent(name="Alice", traits={"role": "A"}),
            Agent(name="Bob", traits={"role": "B"}),
        ],
        ExecutionPlan().bind(role("A"), human()).bind(role("B"), human()),
    )
    data = explain_data(experiment)
    assert data["steps"][1]["history_recipients"] == {"first": []}
    assert data["steps"][2]["history_recipients"] == {
        "first": ["Alice"],
        "second": ["Bob"],
    }
    html = render_html(experiment)
    assert "no applicable own history" in html
    assert "recall ≤ 1 own step(s)" in html
    assert "recall ≤ 2 own step(s)" not in html
    assert "applies to: no assigned participant" in html
    assert "skipped work contributes no history" in html


def test_expression_branch_labels_keep_the_deciding_answer_visible():
    from edsl.workflows.definition import (
        ExpressionCondition,
        AllCondition,
        StepCompletedCondition,
    )
    from edsl.workflows.expression_syntax import parse_expression
    from edsl.workflows.explain import condition_text

    for syntax in [
        'answer("long-protocol-turn-2", "decision")=="Reject"',
        '"Reject"==answer("long-protocol-turn-2", "decision")',
    ]:
        condition = AllCondition(
            (
                StepCompletedCondition("long-protocol-turn-2"),
                ExpressionCondition(parse_expression(syntax)),
            )
        )
        assert (
            condition_text(condition.to_dict(), {"long-protocol-turn-2": 1})
            == '(completed(02) and 02.decision = "Reject")'
        )
    expression = ExpressionCondition(parse_expression('answer("source","amount")+1==3'))
    assert 'answer("source", "amount")' in condition_text(
        expression.to_dict(), {"source": 0}
    )


def test_one_sided_dynamic_bound_is_visible():
    from dataclasses import replace

    exp = load_template("trust").expand()
    step = exp.workflow.steps[1]
    high = step.answer_bounds["returned"][1]
    steps = list(exp.workflow.steps)
    steps[1] = replace(step, answer_bounds={"returned": (None, high)})
    changed = WorkflowExperiment(
        replace(exp.workflow, steps=tuple(steps)),
        exp.states,
        exp.agents,
        exp.execution_plan,
    )
    report = render_html(changed)
    assert "Runtime bounds:" in report
    assert "returned ≤" in report


def test_cli_exports_and_refuses_overwrite(tmp_path):
    from edsl.cli_commands.orchestration_explain import register_explain_command

    group = click.Group()
    register_explain_command(group)
    path = tmp_path / "experiment.json"
    public_goods_experiment().save(path)
    before = path.read_bytes()
    dest = tmp_path / "report.html"
    result = CliRunner().invoke(
        group, ["explain", "--file", str(path), "--output", str(dest)]
    )
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)
    assert receipt["status"] == "ok" and receipt["data"]["model_calls"] == 0
    assert receipt["data"]["browser_open_requested"] is False
    assert path.read_bytes() == before
    saved = dest.read_bytes()
    result = CliRunner().invoke(
        group, ["explain", "--file", str(path), "--output", str(dest)]
    )
    assert result.exit_code == 5 and json.loads(result.output)["status"] == "error"
    assert dest.read_bytes() == saved


def test_choice_table_shows_rows_and_escapes_labels():
    from edsl import QuestionMatrix

    label = '<img src=x onerror="alert(1)">'
    workflow = Workflow("Choice table")
    workflow.step(
        "choose",
        Survey(
            [
                QuestionMatrix(
                    question_name="choices",
                    question_text="Choose.",
                    question_items=[label, "Second row"],
                    question_options=["A", "B"],
                )
            ]
        ),
        assigned_to=role("player"),
    )
    exp = WorkflowExperiment(
        workflow.compile(),
        [],
        [Agent(name="A", traits={"role": "player"})],
        ExecutionPlan().bind(role("player"), human()),
    )
    report = render_html(exp)
    assert 'class="choice-table"' in report
    assert "2 rows × A / B" in report
    assert label not in report
    assert "&lt;img" in report
    assert '<th scope="row">Second row</th>' in report


def test_repeated_machine_settings_keep_differences_and_missing_values_visible():
    from edsl.workflows.explain import constants_summary

    exp = load_template("belief-elicitation").expand({"groups": 2, "rounds": 2})
    summary = constants_summary(explain_data(exp)["states"])
    assert summary.count("information-demo") == 1
    assert "4 instances" in summary
    assert 'class="constant-variants"' in summary
    assert "<details open" not in summary
    for group in (1, 2):
        for round in (1, 2):
            assert f"group-{group}/round-{round}" in summary
            assert f"belief-g{group}-r{round}" in summary
    # Missing is distinct from null, and bool is distinct from numeric 1.
    states = [
        {
            "state_id": "<script>one</script>",
            "definition": {
                "machines": {"ledger": {"constants": {"x": 1, "optional": None}}}
            },
        },
        {
            "state_id": "two",
            "definition": {"machines": {"ledger": {"constants": {"x": True}}}},
        },
    ]
    summary = constants_summary(states)
    assert "No common constants" in summary
    assert "Values varying by instance: x, optional" in summary
    assert "Not declared" in summary and "null" in summary
    assert "<script>" not in summary and "&lt;script&gt;one" in summary


def test_timing_and_state_gates_have_readable_summaries_without_embedded_definitions():
    from edsl.workflows.explain import (
        condition_text,
        timing_summary,
        completion_summary,
    )

    exp = load_template("dutch-auction").expand({"price_seconds": 5, "price_levels": 3})
    data = explain_data(exp)
    step = data["steps"][1]
    indices = {s["name"]: i for i, s in enumerate(data["steps"])}
    label = condition_text(step["condition"], indices)
    assert label == 'open(dutch-g1-r1["group-1/round-1"].ledger)'
    assert len(label) < 80 and "definition" not in label
    assert (
        timing_summary(step, indices)
        == '0s–5s after 01 settled; timeout: decision="Pass"'
    )
    assert 'First decision="Buy"' in completion_summary(step)
    html = render_html(exp)
    assert "Server time determines expiry" in html
    assert "0s–5s after 01 settled" in html
    assert "remaining uncommitted" in html.lower()
    diagram = html.split("<svg", 1)[1].split("</svg>", 1)[0]
    assert "finish: first decision=&quot;Buy&quot;" in diagram
    assert (
        exp.to_dict()
        == load_template("dutch-auction")
        .expand({"price_seconds": 5, "price_levels": 3})
        .to_dict()
    )


def test_unanchored_and_separately_anchored_timing_is_not_called_a_shared_period():
    from edsl.workflows.explain import timing_summary

    assert (
        timing_summary(
            {"metadata": {"deadline": {"seconds": 2, "on_expiry": "skip"}}}, {}
        )
        == "expires 2s after item opening; timeout: skip"
    )
    text = timing_summary(
        {
            "metadata": {
                "not_before": {"seconds": 0, "anchor_step": "one"},
                "deadline": {"seconds": 5, "anchor_step": "two", "on_expiry": "skip"},
            }
        },
        {"one": 0, "two": 1},
    )
    assert (
        text
        == "release 0s after 01 settled; expires 5s after 02 settled; timeout: skip"
    )
