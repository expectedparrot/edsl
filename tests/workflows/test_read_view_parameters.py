"""Author-controlled read context restricts a view before it is persisted or rendered."""

from copy import deepcopy
from html import unescape
import json

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.sharedstate import SharedState, SharedStateMap, Machine
from edsl.sharedstate.model import resolve_read, step_to_dict, step_from_dict
from edsl.sharedstate.steps import StepContext
from edsl.sharedstate.exceptions import SharedStateAuthoringError
from edsl.workflows import WorkflowExperiment
from edsl.workflows.live import LiveWorkflow


def test_read_parameter_roundtrip_literals_and_identity_isolation():
    machine = Machine("view", constants={}, fields={}, commands={}, view={})
    state = SharedStateMap(SharedState(ledger=machine), state_id="resource")
    parameters = {"block": "1", "literal": {"$answer": "secret"}, "nested": [1, None]}
    read = state.by("group").ledger.read(step_id="read", view_parameters=parameters)
    parameters["block"] = "changed"
    payload = step_to_dict(read)
    reopened = step_from_dict(payload)
    assert step_to_dict(reopened) == payload
    payload["view_parameters"]["nested"].append(2)
    assert read.view_parameters["nested"] == [1, None]
    assert reopened.view_parameters["nested"] == [1, None]
    context = StepContext(
        {"secret": "must not resolve"},
        "item",
        agent_traits={
            "slot": "Alice",
            "view_parameters": {"block": "spoof"},
            "execution_id": "spoof",
        },
        run_context={"view_parameters": {"block": "also spoof"}},
    )
    op = resolve_read(reopened, context)
    assert op.runtime_context["view_parameters"] == read.view_parameters
    assert op.runtime_context["view_parameters"]["literal"] == {"$answer": "secret"}
    assert op.runtime_context["slot"] == "Alice"
    assert op.runtime_context["execution_id"] == "item"
    legacy = state.by("group").ledger.read(step_id="old")
    assert "view_parameters" not in step_to_dict(legacy)
    assert resolve_read(legacy, context).runtime_context["view_parameters"] == {}


@pytest.mark.parametrize(
    "parameters", [[], None, {"block": float("nan")}, {1: "bad"}, {"x": object()}]
)
def test_malformed_read_parameters_fail_before_execution(parameters):
    machine = Machine("view", constants={}, fields={}, commands={}, view={})
    state = SharedStateMap(SharedState(ledger=machine), state_id="resource")
    payload = step_to_dict(state.by("group").ledger.read())
    payload["view_parameters"] = parameters
    with pytest.raises((ValueError, TypeError, SharedStateAuthoringError)):
        step_from_dict(payload)


def test_cli_parameters_select_only_current_problem_and_survive_resume(tmp_path):
    runner = CliRunner()
    draft, machine, survey = [
        tmp_path / f"{name}.json" for name in ["draft", "machine", "survey"]
    ]

    def cli(*args, ok=True):
        result = runner.invoke(app, list(map(str, args)))
        data = json.loads(result.output)
        assert (result.exit_code == 0) == ok, result.output
        assert data["status"] == ("ok" if ok else "error")
        return data

    cli("state", "init", "--name", "Private task bank", "--output", machine)
    cli(
        "state",
        "field",
        machine,
        "--name",
        "book",
        "--type",
        "map(text,sequence(integer))",
        "--initial",
        '{"1":[12,34],"2":[56,78]}',
    )
    cli(
        "state",
        "view",
        machine,
        "--field",
        'problem=get(field("book"),current("view_parameters.block"),[])',
        "--field",
        'slot=current("slot")',
    )
    cli(
        "surveys",
        "create",
        "--question-type",
        "multiple_choice",
        "--question-name",
        "ack",
        "--question-text",
        "Numbers: {{ shared_state.ledger.problem }}",
        "--option",
        "Continue",
        "--output",
        survey,
    )
    cli(
        "orchestration", "author", "init", "--name", "Private blocks", "--output", draft
    )
    cli(
        "orchestration",
        "author",
        "participant",
        draft,
        "--name",
        "A",
        "--instruction",
        "Answer using the displayed information.",
        "--trait",
        'slot="Alice"',
        "--trait",
        'view_parameters={"block":"2"}',
    )
    cli(
        "orchestration",
        "author",
        "state",
        draft,
        "--name",
        "bank",
        "--machine",
        f"ledger={machine}",
    )
    for block in ["1", "2"]:
        after = ["--after", "block-1"] if block == "2" else []
        cli(
            "orchestration",
            "author",
            "step",
            draft,
            "--name",
            f"block-{block}",
            "--participant",
            "A",
            "--survey",
            survey,
            *after,
        )
        args = [
            "orchestration",
            "author",
            "state-read",
            draft,
            "--step",
            f"block-{block}",
            "--state",
            "bank",
            "--machine",
            "ledger",
            "--scope",
            "group",
        ]
        before = draft.read_bytes()
        for invalid in [
            ["--parameter", "block=NaN"],
            ["--parameter", "=1"],
            ["--parameter", "x.y=1"],
            ["--parameter", "block=1", "--parameter", "block=2"],
        ]:
            cli(*args, *invalid, ok=False)
            assert draft.read_bytes() == before
        cli(*args, "--parameter", f'block="{block}"')
    path = tmp_path / "experiment.json"
    cli("orchestration", "author", "build", draft, "--output", path)
    report = tmp_path / "walkthrough.html"
    cli("orchestration", "explain", "--file", path, "--output", report)
    html = unescape(report.read_text())
    assert 'View parameters: {"block": "1"}' in html
    assert 'read ledger {"block": "2"}' in html
    experiment = WorkflowExperiment.from_dict(json.loads(path.read_text()))
    assert (
        WorkflowExperiment.from_dict(experiment.to_dict()).to_dict()
        == experiment.to_dict()
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        first = run.snapshot("A")["items"][0]
        stored = run.store.rendered_item(first["id"])
        assert stored["shared_state"] == {
            "ledger": {"problem": [12, 34], "slot": "Alice"}
        }
        assert "56" not in first["questions"][0]["question_text"]
        run.submit("A", first["id"], {"ack": "Continue"})
        second = run.snapshot("A")["items"][0]
        assert run.store.rendered_item(second["id"])["shared_state"] == {
            "ledger": {"problem": [56, 78], "slot": "Alice"}
        }
    finally:
        run.close()
    restored = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        assert restored.snapshot("A")["items"][0]["id"] == second["id"]
        assert restored.store.rendered_item(second["id"])["shared_state"]["ledger"][
            "problem"
        ] == [56, 78]
        restored.submit("A", second["id"], {"ack": "Continue"})
    finally:
        restored.close()
    altered = deepcopy(experiment.to_dict())
    altered["workflow"]["steps"][1]["reads"][0]["view_parameters"]["block"] = "1"
    with pytest.raises(ValueError, match="different experiment"):
        LiveWorkflow(
            WorkflowExperiment.from_dict(altered), tmp_path / "run", resume=True
        )
