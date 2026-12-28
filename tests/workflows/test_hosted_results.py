"""Saved-workflow analysis preserves assignment denominators and attribution."""

import json
from collections import Counter
from copy import deepcopy
from uuid import uuid4

import pytest
from click.testing import CliRunner

from edsl import Results
from edsl.__main__ import app
from edsl._data_contracts import definition_fingerprint
from edsl.workflows.hosted_export import save_run_file_tree
from edsl.workflows.hosted_results import run_results
from edsl.workflows.templates import load_template


def recount(record):
    record["counts"] = dict(Counter(i["status"] for i in record["items"]))


@pytest.fixture
def record():
    experiment = load_template("battle-of-sexes").expand({"rounds": 2})
    definition = experiment.to_dict()
    definition["execution_plan"]["bindings"] = [
        {
            "selector": {"traits": {"position": p}},
            "executor": {"kind": "human", "options": {}}
            if p == 1
            else {"kind": "llm", "options": {"model": "test", "service": "test"}},
        }
        for p in (1, 2)
    ]
    from edsl.workflows import WorkflowExperiment

    experiment = WorkflowExperiment.from_dict(definition)
    run_id = str(uuid4())
    record = {
        "type": "hosted_experiment_run",
        "version": 1,
        "id": run_id,
        "status": "running",
        "definition": definition,
        "definition_hash": definition_fingerprint(definition),
        "items": [],
        "events": [],
        "executions": [],
        "presentation": None,
    }
    for step in experiment.workflow.steps:
        for agent in experiment.agents:
            item = {
                "id": str(uuid4()),
                "instance_id": run_id,
                "step_name": step.name,
                "participant_id": agent.name,
                "status": "blocked",
                "answers": None,
                "rendered": None,
                "executor": experiment.execution_plan.resolve(agent.traits).to_dict(),
                "expiry_action": None,
            }
            record["items"].append(item)
            if not step.name.endswith("choose"):
                continue
            if step.name == "g1-r2-choose" and agent.traits["position"] == 1:
                item["status"] = "skipped"
                continue
            item["status"] = "completed"
            item["answers"] = {"action": "Opera"}
            frozen = step.survey.to_dict()
            frozen["questions"][0]["question_text"] = f"Frozen choice for {agent.name}"
            frozen["questions"][0]["question_options"] = ["Football", "Opera"]
            item["rendered"] = {"survey": frozen, "state_versions": {"recorded": 3}}
            if agent.traits["position"] == 1:
                continue
            late = step.name == "g1-r2-choose"
            if late:
                item.update(expiry_action="answer", response_source="timeout")
            else:
                item["answers"]["action"] = "Football"
            execution_id = str(uuid4())
            response = {
                "outcome": "succeeded",
                "answers": {"action": "Football"},
                "error_kind": None,
                "evidence": {
                    "source": "scripted_test",
                    "calls": [
                        {
                            "question": "action",
                            "system_prompt": "Recorded system",
                            "user_prompt": "LATE PROMPT" if late else "Recorded user",
                            "response": "Football",
                        }
                    ],
                },
            }
            request_survey = deepcopy(frozen)
            request_survey["questions"][0]["question_text"] = "Claim-time choice"
            record["executions"].append(
                {
                    "id": execution_id,
                    "run_id": run_id,
                    "work_item_id": item["id"],
                    "request": {
                        "agent": agent.to_dict(),
                        "survey": request_survey,
                        "executor": item["executor"],
                        "definition_hash": record["definition_hash"],
                    },
                    "response": response,
                    "response_hash": definition_fingerprint(response),
                    "receipt": {"id": execution_id, "accepted": not late},
                }
            )
    recount(record)
    return record


def test_projection_keeps_all_assignments_defaults_and_claim_time_evidence(record):
    original = deepcopy(record)
    results, receipt = run_results(record, ["g1-r*-choose", "g1-r1-choose"])
    assert record == original
    assert receipt["row_count"] == 4
    assert receipt["response_sources"] == {
        "human": 1,
        "llm": 1,
        "unanswered": 1,
        "timeout": 1,
    }
    assert receipt["selected_steps"] == ["g1-r1-choose", "g1-r2-choose"]
    by_source = {row.scenario["hosted_response_source"]: row for row in results}
    human, llm, skipped, timeout = (
        by_source[s] for s in ["human", "llm", "unanswered", "timeout"]
    )
    assert human.answer == timeout.answer == {"action": "Opera"}
    assert llm.answer == {"action": "Football"} and skipped.answer == {}
    assert human.scenario["hosted_model_placeholder"] is True
    assert llm.scenario["hosted_model_placeholder"] is False
    assert llm.scenario["hosted_evidence_source"] == "scripted_test"
    assert (
        llm["question_to_attributes"]["action"]["question_text"] == "Claim-time choice"
    )
    assert human["question_to_attributes"]["action"]["question_options"] == [
        "Football",
        "Opera",
    ]
    assert skipped["question_to_attributes"]["action"]["question_text"] is None
    assert str(llm["prompt"]["action_user_prompt"]) == "Recorded user"
    assert human["prompt"] == skipped["prompt"] == timeout["prompt"] == {}
    assert "action_raw_model_response" not in timeout["raw_model_response"]
    late = timeout["metadata"]["hosted_experiment"]["executions"][0]
    assert late["receipt"]["accepted"] is False
    assert late["response"]["evidence"]["calls"][0]["user_prompt"] == "LATE PROMPT"
    for row in results:
        saved = row["metadata"]["hosted_experiment"]["work_item"]
        assert saved == next(
            i for i in record["items"] if i["id"] == row.scenario["hosted_work_item_id"]
        )
        assert row["raw_model_response"]["action_question_presented"] is None


@pytest.mark.parametrize("suffix", ["json", "ep"])
def test_cli_package_reopens_and_queries_with_native_results(
    tmp_path, monkeypatch, record, suffix
):
    from edsl.cli_commands import orchestration_hosted

    monkeypatch.setattr(
        orchestration_hosted,
        "HostedClient",
        lambda *args: pytest.fail("local projection must not access Coopr"),
    )
    source, output = tmp_path / f"run.{suffix}", tmp_path / "choices.ep"
    if suffix == "ep":
        save_run_file_tree(record, record["id"], source)
    else:
        source.write_text(json.dumps(record))
    args = [
        "orchestration",
        "hosted",
        "results",
        "--file",
        str(source),
        "--step",
        "g1-r*-choose",
        "--output",
        str(output),
    ]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, (result.output, result.exception)
    receipt = json.loads(result.output)
    assert receipt["status"] == "ok" and receipt["warnings"] == []
    assert "Football" not in result.output and receipt["data"]["model_calls"] == 0
    restored = Results.git.load(output, sync_coop=False)
    assert len(restored) == 4 and output.stat().st_mode & 0o777 == 0o600
    result = CliRunner().invoke(
        app,
        [
            "results",
            "sql",
            str(output),
            "--query",
            "SELECT [scenario.hosted_response_source] AS source, COUNT(*) AS n FROM self GROUP BY 1",
        ],
    )
    assert result.exit_code == 0, result.output
    assert {r["source"]: r["n"] for r in json.loads(result.output)["data"]["rows"]} == {
        "human": 1,
        "llm": 1,
        "timeout": 1,
        "unanswered": 1,
    }
    result = CliRunner().invoke(app, ["validate", "--file", str(output)])
    assert (
        result.exit_code == 0 and json.loads(result.output)["data"]["result_count"] == 4
    )
    original = output.read_bytes()
    repeated = CliRunner().invoke(app, args)
    assert repeated.exit_code == 5 and output.read_bytes() == original


@pytest.mark.parametrize("status", ["blocked", "failed"])
def test_partial_run_does_not_drop_blocked_seats_or_invent_frozen_questions(
    record, status
):
    for item in record["items"]:
        item.update(
            status=status,
            answers=None,
            rendered=None,
            executor=None,
            expiry_action=None,
        )
        item.pop("response_source", None)
    record["executions"] = []
    recount(record)
    results, receipt = run_results(record, ["*-choose"])
    assert receipt["row_count"] == 4 and receipt["response_sources"] == {
        "unanswered": 4
    }
    assert all(
        row.answer == {} and not row.scenario["hosted_form_frozen"] for row in results
    )
    if status == "failed":
        from edsl.results.answer_health import answer_health

        assert {row["status"] for row in answer_health(results)} == {"failed"}


def test_real_service_configuration_projects_without_provider_or_catalog_requests(
    monkeypatch, record
):
    import socket

    def no_network(*args, **kwargs):
        pytest.fail("Results projection attempted network access")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    config = {
        "kind": "llm",
        "options": {
            "model": "gpt-4o",
            "service": "openai",
            "parameters": {"temperature": 0.2},
        },
    }
    record["definition"]["execution_plan"]["bindings"][1]["executor"] = config
    record["definition_hash"] = definition_fingerprint(record["definition"])
    for item in record["items"]:
        if item["executor"]["kind"] == "llm":
            item["executor"] = deepcopy(config)
    for execution in record["executions"]:
        execution["request"]["executor"] = deepcopy(config)
        execution["request"]["definition_hash"] = record["definition_hash"]
    results, _ = run_results(record, ["*-choose"])
    row = next(r for r in results if r.scenario["hosted_response_source"] == "llm")
    assert row.model.to_dict()["model"] == "gpt-4o"
    assert row.model.to_dict()["parameters"]["temperature"] == 0.2


@pytest.mark.parametrize("kind", ["array", "bad_archive", "no_run"])
def test_bad_local_inputs_return_json_errors_without_partial_packages(tmp_path, kind):
    from edsl import FileTree

    source = tmp_path / ("input.json" if kind == "array" else "input.ep")
    output = tmp_path / "results.ep"
    if kind == "no_run":
        FileTree({"README.md": "No run here"}).git.save(source, sync_coop=False)
    else:
        source.write_text("[]" if kind == "array" else "not a package")
    result = CliRunner().invoke(
        app,
        [
            "orchestration",
            "hosted",
            "results",
            "--file",
            str(source),
            "--step",
            "*",
            "--output",
            str(output),
        ],
    )
    assert result.exit_code == 5, (result.output, result.exception)
    assert json.loads(result.output)["status"] == "error"
    assert not output.exists()


@pytest.mark.parametrize("pattern", ["no-such-step", "*"])
def test_bad_or_incompatible_step_selection_is_rejected(record, pattern):
    with pytest.raises(ValueError):
        run_results(record, [pattern])


@pytest.mark.parametrize(
    "change",
    [
        "missing",
        "duplicate",
        "foreign",
        "answer",
        "timeout",
        "receipt",
        "request",
        "call",
    ],
)
def test_inconsistent_selected_evidence_is_rejected(record, change):
    if change == "missing":
        record["items"].pop(0)
    elif change == "duplicate":
        record["items"].append(deepcopy(record["items"][0]))
    elif change == "foreign":
        record["executions"][0]["run_id"] = str(uuid4())
    elif change == "answer":
        record["items"][0]["answers"]["unknown"] = 0
    elif change == "timeout":
        record["items"][0]["response_source"] = "timeout"
    elif change == "receipt":
        record["executions"][0]["receipt"]["accepted"] = False
    elif change == "request":
        record["executions"][0]["request"]["agent"]["name"] = "another-person"
    else:
        execution = record["executions"][0]
        execution["response"]["evidence"]["calls"][0]["question"] = "unknown"
        execution["response_hash"] = definition_fingerprint(execution["response"])
    recount(record)
    with pytest.raises(ValueError):
        run_results(record, ["*-choose"])


def scripted_record():
    """One human and one literal partner; no external executions."""
    from edsl.workflows import WorkflowExperiment

    data = load_template("battle-of-sexes").expand({"rounds": 1}).to_dict()
    data["workflow"]["steps"] = data["workflow"]["steps"][:1]
    data["execution_plan"]["bindings"] = [
        {
            "selector": {"traits": {"position": position}},
            "executor": {"kind": "human", "options": {}}
            if position == 1
            else {"kind": "scripted", "options": {"answers": {"action": "Football"}}},
        }
        for position in (1, 2)
    ]
    experiment = WorkflowExperiment.from_dict(data)
    run_id = str(uuid4())
    record = {
        "type": "hosted_experiment_run",
        "version": 1,
        "id": run_id,
        "status": "running",
        "definition": data,
        "definition_hash": definition_fingerprint(data),
        "items": [],
        "events": [],
        "executions": [],
    }
    for agent in experiment.agents:
        executor = experiment.execution_plan.resolve(agent.traits).to_dict()
        script = executor["kind"] == "scripted"
        record["items"].append(
            {
                "id": str(uuid4()),
                "instance_id": run_id,
                "step_name": experiment.workflow.steps[0].name,
                "participant_id": agent.name,
                "executor": executor,
                "status": "completed" if script else "in_progress",
                "answers": {"action": "Football"} if script else None,
                "rendered": {"survey": experiment.workflow.steps[0].survey.to_dict()},
                "expiry_action": None,
            }
        )
    recount(record)
    return record


def test_scripted_projection_is_distinct_from_humans_models_and_timeouts():
    record = scripted_record()
    results, receipt = run_results(record, ["*"])
    row = results[1]
    assert receipt["response_sources"] == {"unanswered": 1, "scripted": 1}
    assert row.scenario["hosted_response_source"] == "scripted"
    assert row.scenario["hosted_model_placeholder"] is True
    assert row.answer == {"action": "Football"}
    assert row["prompt"] == {}
    assert (
        row["raw_model_response"]["action_response_metadata"]["provider_calls_attempted"]
        == 0
    )
    assert (
        row["metadata"]["hosted_experiment"]["model_basis"]
        == "scripted_executor_placeholder"
    )
    record["items"][1].update(
        response_source="timeout", expiry_action="answer", answers={"action": "Opera"}
    )
    results, receipt = run_results(record, ["*"])
    assert receipt["response_sources"] == {"unanswered": 1, "timeout": 1}
    assert results[1].answer == {"action": "Opera"}


@pytest.mark.parametrize("change", ["answers", "form", "model_execution"])
def test_scripted_projection_rejects_conflicting_evidence(change):
    record = scripted_record()
    item = record["items"][1]
    if change == "answers":
        item["answers"]["action"] = "Opera"
    elif change == "form":
        item["rendered"] = None
    else:
        record["executions"].append(
            {
                "id": str(uuid4()),
                "run_id": record["id"],
                "work_item_id": item["id"],
                "receipt": {"accepted": False},
            }
        )
    with pytest.raises(ValueError, match="Scripted"):
        run_results(record, ["*"])
