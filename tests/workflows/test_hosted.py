"""Coopr CLI transport and saved-interview checks; no real service calls."""

import copy
import json
from pathlib import Path
from uuid import uuid4

import pytest
from click.testing import CliRunner
from filelock import FileLock

from edsl import Agent, Model, QuestionMultipleChoice
from edsl.__main__ import app
from edsl.cli_commands import orchestration_hosted as cli
from edsl.workflows.hosted import HostedClient, HostedError, settlement_for


@pytest.fixture
def interview():
    survey = QuestionMultipleChoice(
        question_name="action",
        question_text="Choose.",
        question_options=["Opera", "Football"],
    ).to_survey()
    agent = Agent(name="one", traits={"position": 1})
    results = (
        survey.by(agent)
        .by(Model("test", canned_response="Opera"))
        .run(
            disable_remote_inference=True,
            disable_remote_cache=True,
            cache=False,
            progress_bar=False,
            print_exceptions=False,
        )
    )
    return {
        "id": str(uuid4()),
        "request": {
            "survey": survey.to_dict(),
            "agent": agent.to_dict(),
            "executor": {
                "kind": "llm",
                "options": {"model": "test", "service": "test"},
            },
        },
        "receipt": None,
    }, results


class FakeClient:
    url = "http://localhost:9999"

    def __init__(self, url=None):
        pass

    def launch(self, deployment_id, run_id):
        return {
            "id": str(run_id),
            "created": True,
            "participant_links": [{"path": "/play#token=private"}],
        }

    def claim(self, run_id, claim_id):
        self.execution["id"] = claim_id
        return {"state": "claimed", "execution": self.execution}

    def settle(self, run_id, execution_id, response):
        type(self).submissions.append(response)
        return {
            "id": execution_id,
            "accepted": True,
            "reason": None,
            "run_status": "running",
        }

    def heartbeat(self, run_id, execution_id):
        return {"id": execution_id, "lease_expires_at": "later"}


@pytest.fixture
def fake(monkeypatch, interview):
    FakeClient.execution = copy.deepcopy(interview[0])
    FakeClient.submissions = []
    monkeypatch.setattr(cli, "HostedClient", FakeClient)
    return FakeClient


def invoke(*args):
    result = CliRunner().invoke(app, ["orchestration", "hosted", *map(str, args)])
    assert result.exit_code == 0, (result.output, result.exception)
    parsed = json.loads(result.output)
    assert parsed["status"] == "ok", parsed
    return parsed["data"]


@pytest.mark.parametrize("valid", [True, False])
def test_validate_reports_counts_and_uses_validation_exit_code(
    tmp_path, monkeypatch, valid
):
    from edsl.workflows.templates import load_template

    source = tmp_path / "experiment.json"
    experiment = load_template("battle-of-sexes").expand({"rounds": 1})
    experiment.save(source)
    report = {
        "type": "hosted_experiment_validation",
        "version": 1,
        "valid": valid,
        "counts": {"participants": 2, "steps": 2, "work_items_upper_bound": 4},
        "limits": {"participants": 32, "steps": 200, "work_items_upper_bound": 2000},
        "errors": [] if valid else ["Unsupported host presentation"],
    }
    client = HostedClient.__new__(HostedClient)
    calls = []

    def request(method, path, payload=None):
        calls.append((method, path))
        assert payload == {"definition": experiment.to_dict(), "presentation": None}
        return report

    monkeypatch.setattr(client, "request", request)
    monkeypatch.setattr(cli, "HostedClient", lambda url: client)
    result = CliRunner().invoke(
        app, ["orchestration", "hosted", "validate", "--file", str(source)]
    )
    value = json.loads(result.output)
    assert calls == [("POST", "experiments/validate")]
    if valid:
        assert result.exit_code == 0 and value["data"] == report
    else:
        assert result.exit_code == 5
        assert value["error"]["code"] == "HOSTED_DEFINITION_INVALID"
        assert value["error"]["details"] == [report]
        assert value["error"]["message"] == report["errors"][0]
    assert list(tmp_path.iterdir()) == [source]


@pytest.mark.parametrize(
    "report",
    [
        {},
        {
            "type": "hosted_experiment_validation",
            "version": 1,
            "valid": "false",
            "errors": [],
        },
    ],
)
def test_validate_rejects_malformed_host_reports(monkeypatch, report):
    client = HostedClient.__new__(HostedClient)
    monkeypatch.setattr(client, "request", lambda *args: report)
    with pytest.raises(HostedError, match="invalid validation report"):
        client.validate({})


def test_jobs_ledger_preserves_pagination_cost_unknowns_and_saved_output(
    tmp_path, monkeypatch
):
    client = HostedClient.__new__(HostedClient)
    run_id = str(uuid4())
    paths = []
    ledger = {
        "run_id": run_id,
        "page": 2,
        "page_size": 17,
        "total": 18,
        "jobs": [{"recorded_cost_credits": None}, {"recorded_cost_credits": 0}],
        "summary": {"recorded_cost_credits": 0, "jobs_with_recorded_cost": 1},
    }

    def request(method, path, payload=None):
        assert method == "GET" and payload is None
        paths.append(path)
        return ledger

    monkeypatch.setattr(client, "request", request)
    monkeypatch.setattr(cli, "HostedClient", lambda url: client)
    assert invoke("jobs", run_id, "--page", 2, "--page-size", 17) == ledger
    path = tmp_path / "jobs.json"
    receipt = invoke("jobs", run_id, "--page", 2, "--page-size", 17, "--output", path)
    assert json.loads(path.read_text()) == ledger
    assert "jobs" not in receipt and receipt["summary"] == ledger["summary"]
    assert paths == [f"experiment-runs/{run_id}/jobs?page=2&page_size=17"] * 2
    for page, size in [(0, 25), (1, 101), (True, 25)]:
        with pytest.raises(ValueError):
            client.jobs(run_id, page=page, page_size=size)
    assert len(paths) == 2


def test_link_recovery_saves_private_receipt_and_reuses_without_rotation(
    tmp_path, monkeypatch
):
    client = HostedClient.__new__(HostedClient)
    client.url = "http://localhost:9999"
    run_id = str(uuid4())
    person = "Player / Ω"
    token = "a" * 43
    path = tmp_path / "replacement.json"
    calls = []

    def request(method, route, payload=None):
        calls.append((method, route, payload))
        if method == "GET":
            return {
                "participants": [
                    {
                        "name": person,
                        "executor": {"kind": "human"},
                        "link_generation": 0,
                    },
                    {
                        "name": "AI",
                        "executor": {"kind": "llm"},
                        "link_generation": None,
                    },
                ]
            }
        assert json.loads(path.read_text())["request"] == payload
        return {
            "participant": person,
            "generation": 1,
            "replacement_id": str(uuid4()),
            "path": f"/api/v0/experiment-runs/{run_id}/play#token={token}",
        }

    monkeypatch.setattr(client, "request", request)
    monkeypatch.setattr(cli, "HostedClient", lambda url: client)
    assert invoke("links", run_id)["participants"] == [
        {"participant": person, "generation": 0}
    ]
    args = [
        "replace-link",
        run_id,
        "--participant",
        person,
        "--expect-generation",
        "0",
        "--reason",
        "Lost browser",
        "--output",
        str(path),
    ]
    first = invoke(*args)
    second = invoke(*args)
    assert first["reused"] is False and second["reused"] is True
    assert len(calls) == 2
    assert calls[1] == (
        "POST",
        f"experiment-runs/{run_id}/participant-links",
        {"participant": person, "reason": "Lost browser", "expected_generation": 0},
    )
    assert token in path.read_text() and token not in json.dumps([first, second])
    assert path.stat().st_mode & 0o777 == 0o600
    args[args.index("Lost browser")] = "Different reason"
    failed = CliRunner().invoke(app, ["orchestration", "hosted", *args])
    assert failed.exit_code == 5 and token not in failed.output
    assert len(calls) == 2


def test_lost_link_acknowledgement_keeps_generation_and_pending_receipt(
    tmp_path, monkeypatch
):
    client = HostedClient.__new__(HostedClient)
    client.url = "http://localhost:9999"
    run_id = str(uuid4())
    path = tmp_path / "replacement.json"
    calls = []

    def request(method, route, payload=None):
        calls.append(payload)
        assert json.loads(path.read_text())["request"] == payload
        if len(calls) == 1:
            raise HostedError("Synthetic lost acknowledgement")
        raise HostedError("Stale generation", 409)

    monkeypatch.setattr(client, "request", request)
    monkeypatch.setattr(cli, "HostedClient", lambda url: client)
    args = [
        "orchestration",
        "hosted",
        "replace-link",
        run_id,
        "--participant",
        "person",
        "--expect-generation",
        "0",
        "--reason",
        "Lost link",
        "--output",
        str(path),
    ]
    first = CliRunner().invoke(app, args)
    assert first.exit_code == 6 and len(calls) == 1
    second = CliRunner().invoke(app, args)
    assert second.exit_code == 5 and len(calls) == 2
    assert "new output path" in json.loads(second.output)["error"]["message"]
    assert calls[0] == calls[1] and "link" not in json.loads(path.read_text())


def test_result_matches_claim_and_retains_actual_prompts(interview):
    execution, results = interview
    payload = settlement_for(execution, results)
    assert payload["answers"] == {"action": "Opera"}
    assert payload["evidence"]["source"] == "scripted_test"
    call = payload["evidence"]["calls"][0]
    assert "Choose." in call["user_prompt"]
    assert "Opera" in call["response"]


@pytest.mark.parametrize(
    "change", ["agent", "survey", "model", "missing_response", "row_count"]
)
def test_result_mismatch_rejected(interview, change):
    execution, results = interview
    if change == "agent":
        execution["request"]["agent"]["traits"]["position"] = 2
    elif change == "survey":
        execution["request"]["survey"]["questions"][0]["question_text"] = (
            "A different choice"
        )
    elif change == "model":
        execution["request"]["executor"]["options"]["parameters"] = {"temperature": 0.9}
    elif change == "missing_response":
        results[0]["raw_model_response"].clear()
    else:
        results.data.append(results[0])
    with pytest.raises(ValueError):
        settlement_for(execution, results)


def test_claim_saves_job_results_submit_retry_and_private_files(
    tmp_path, fake, interview
):
    run_id = str(uuid4())
    root = tmp_path / "work"
    data = invoke("claim", run_id, "--output", root)
    assert data["state"] == "claimed"
    job = Path(data["job"])
    assert job.suffix == ".ep" and job.is_file()
    claim = Path(data["claim"])
    first_id = json.loads(claim.read_text())["claim_id"]
    assert invoke("claim", run_id, "--output", root)["job"] == str(job)
    assert json.loads(claim.read_text())["claim_id"] == first_id
    result_path = tmp_path / "results.ep"
    interview[1].git.save(result_path, sync_coop=False)
    receipt = invoke("submit", "--claim", claim, "--results", result_path)
    assert receipt["accepted"]
    assert invoke("submit", "--claim", claim, "--results", result_path) == receipt
    assert fake.submissions[0] == fake.submissions[1]
    assert (root / "submission.json").is_file()
    assert claim.stat().st_mode & 0o077 == 0
    assert invoke("heartbeat", "--claim", claim)["id"] == first_id


def test_launch_retry_reuses_id_and_preserves_secret_links(tmp_path, fake, monkeypatch):
    path = tmp_path / "launch.json"
    deployment_id = str(uuid4())
    first = invoke("launch", deployment_id, "--output", path)
    saved = json.loads(path.read_text())

    def no_second_launch(*args, **kwargs):
        raise AssertionError("Completed launch should read the saved receipt")

    monkeypatch.setattr(fake, "launch", no_second_launch)
    retry = invoke("launch", deployment_id, "--output", path)
    assert retry["id"] == first["id"]
    assert retry["reused"]
    assert "#token=private" not in json.dumps(first)
    assert json.loads(path.read_text()) == saved
    assert path.stat().st_mode & 0o077 == 0


def test_lost_claim_ack_reuses_saved_request_id(tmp_path, fake, monkeypatch):
    root = tmp_path / "claim"
    run_id = str(uuid4())
    original = fake.claim
    ids = []

    def lost(self, run_id, claim_id):
        ids.append(claim_id)
        raise HostedError("Reply lost")

    monkeypatch.setattr(fake, "claim", lost)
    result = CliRunner().invoke(
        app, ["orchestration", "hosted", "claim", run_id, "--output", str(root)]
    )
    assert result.exit_code == 6
    assert json.loads(result.output)["status"] == "error"
    assert json.loads((root / "claim.json").read_text())["claim_id"] == ids[0]
    monkeypatch.setattr(fake, "claim", original)
    invoke("claim", run_id, "--output", root)
    assert fake.execution["id"] == ids[0]


def test_claim_directory_is_locked(tmp_path, fake):
    with FileLock(str(tmp_path / ".lock")):
        result = CliRunner().invoke(
            app,
            [
                "orchestration",
                "hosted",
                "claim",
                str(uuid4()),
                "--output",
                str(tmp_path),
            ],
        )
    assert result.exit_code == 2
    assert json.loads(result.output)["error"]["code"] == "WORKER_BUSY"


def test_invalid_definition_still_returns_json_envelope(tmp_path, fake):
    source = tmp_path / "bad.json"
    source.write_text('{"type":"wrong"}')
    result = CliRunner().invoke(
        app,
        [
            "orchestration",
            "hosted",
            "publish",
            "--file",
            str(source),
            "--output",
            str(tmp_path / "out.json"),
        ],
    )
    assert result.exit_code == 5
    assert json.loads(result.output)["status"] == "error"


def test_transport_disallows_redirects_and_redacts_request_failures(monkeypatch):
    import requests

    from edsl.coop import Coop

    monkeypatch.setattr(Coop, "__init__", lambda self, **kwargs: None)
    monkeypatch.setattr(Coop, "has_api_key", True)
    monkeypatch.setattr(Coop, "headers", {"Authorization": "Bearer secret"})
    monkeypatch.setattr(Coop, "api_url", "https://host.example", raising=False)

    def request(*args, **kwargs):
        assert kwargs["allow_redirects"] is False
        raise requests.ConnectionError("Bearer secret")

    monkeypatch.setattr(requests, "request", request)
    with pytest.raises(HostedError) as exc:
        HostedClient().status(str(uuid4()))
    assert "secret" not in str(exc.value)


@pytest.mark.parametrize("with_practice", [False, True])
def test_launch_transport_waits_for_durable_practice_and_retains_retry_id(
    monkeypatch, with_practice
):
    import requests

    client = HostedClient.__new__(HostedClient)
    client.url = "https://host.example"
    client._headers = {"Authorization": "Bearer test-owner"}
    deployment_id, run_id, practice_id = (str(uuid4()) for _ in range(3))
    calls = []

    def request(method, url, **kwargs):
        assert method == "POST"
        assert url == f"https://host.example/api/v0/experiments/{deployment_id}/runs"
        assert kwargs["timeout"] == (30, 120 if with_practice else 30)
        assert kwargs["allow_redirects"] is False
        calls.append(kwargs["json"])
        raise requests.Timeout("Acknowledgement lost")

    monkeypatch.setattr(requests, "request", request)
    for _ in range(2):
        with pytest.raises(HostedError, match="same saved request"):
            client.launch(
                deployment_id,
                run_id,
                practice_deployment_id=practice_id if with_practice else None,
            )
    expected = {"run_id": run_id}
    if with_practice:
        expected["practice_deployment_id"] = practice_id
    assert calls == [expected, expected]


def test_intervention_receipt_survives_lost_ack_and_rejects_changed_request(
    tmp_path, fake, monkeypatch
):
    path = tmp_path / "pause.json"
    run_id = str(uuid4())
    requests = []

    def intervene(self, run, request):
        saved = json.loads(path.read_text())
        assert saved["request"] == request
        assert str(run) == run_id
        requests.append(copy.deepcopy(request))
        if len(requests) == 1:
            raise HostedError("Lost acknowledgement")
        return {"id": request["action_id"], "action": "pause", "run_status": "paused"}

    monkeypatch.setattr(fake, "intervene", intervene, raising=False)
    args = [
        "intervene",
        run_id,
        "pause",
        "--reason",
        "Inspect output",
        "--expect-status",
        "running",
        "--output",
        str(path),
    ]
    initial = CliRunner().invoke(app, ["orchestration", "hosted", *args])
    assert initial.exit_code == 6
    assert json.loads(initial.output)["status"] == "error"
    assert "receipt" not in json.loads(path.read_text())
    successful = invoke(*args)
    assert successful["receipt"]["run_status"] == "paused"
    assert requests[0] == requests[1]
    assert invoke(*args)["reused"] is True and len(requests) == 2
    assert path.stat().st_mode & 0o777 == 0o600
    changed = list(args)
    changed[4] = "Different reason"
    rejected = CliRunner().invoke(app, ["orchestration", "hosted", *changed])
    assert rejected.exit_code == 5 and len(requests) == 2


@pytest.mark.parametrize(
    "action,items",
    [("pause", [str(uuid4())]), ("retry", []), ("resume", [str(uuid4())])],
)
def test_intervention_checks_item_scope_before_sending(tmp_path, action, items):
    args = [
        "orchestration",
        "hosted",
        "intervene",
        str(uuid4()),
        action,
        "--reason",
        "Test",
        "--expect-status",
        "failed",
        "--output",
        str(tmp_path / "action.json"),
    ]
    for item in items:
        args.extend(["--item", item])
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 5
    assert json.loads(result.output)["status"] == "error"
    assert not (tmp_path / "action.json").exists()


def test_automation_is_opt_in_and_saves_cumulative_budget_request(
    tmp_path, fake, monkeypatch
):
    path = tmp_path / "automation.json"
    seen = []

    def automate(self, run_id, request):
        assert json.loads(path.read_text())["request"] == request
        seen.append(copy.deepcopy(request))
        if len(seen) == 1:
            raise HostedError("Lost acknowledgement")
        return {
            "id": request["action_id"],
            "enabled": request["enabled"],
            "max_jobs": request["max_jobs"],
        }

    monkeypatch.setattr(fake, "automate", automate, raising=False)
    args = [
        "automation",
        str(uuid4()),
        "--enabled",
        "--max-jobs",
        "16",
        "--reason",
        "Pilot study",
        "--output",
        str(path),
    ]
    failed = CliRunner().invoke(app, ["orchestration", "hosted", *args])
    assert failed.exit_code == 6
    receipt = invoke(*args)
    assert receipt["receipt"]["enabled"] and receipt["receipt"]["max_jobs"] == 16
    assert seen[0] == seen[1]
    assert invoke(*args)["reused"] and len(seen) == 2
    missing = CliRunner().invoke(
        app, ["orchestration", "hosted", *[v for v in args if v != "--enabled"]]
    )
    assert missing.exit_code != 0 and len(seen) == 2


def test_practice_launch_keeps_policy_across_lost_ack_and_rejects_downgrade(
    tmp_path, fake, monkeypatch
):
    path = tmp_path / "launch.json"
    deployment, practice = str(uuid4()), str(uuid4())
    calls = []

    def launch(self, deployment_id, run_id, *, practice_deployment_id):
        calls.append((str(deployment_id), run_id, practice_deployment_id))
        if len(calls) == 1:
            raise HostedError("Reply lost")
        return {"id": run_id, "created": False, "participant_links": []}

    monkeypatch.setattr(fake, "launch", launch)
    args = [
        "orchestration",
        "hosted",
        "launch",
        deployment,
        "--practice-deployment",
        practice,
        "--output",
        str(path),
    ]
    first = CliRunner().invoke(app, args)
    assert first.exit_code == 6
    saved = json.loads(path.read_text())
    assert saved["practice_deployment_id"] == practice
    second = CliRunner().invoke(app, args)
    assert second.exit_code == 0, second.output
    assert calls[0] == calls[1]
    assert calls[0][2] == practice
    assert CliRunner().invoke(app, args).exit_code == 0
    assert len(calls) == 2
    for bad in [[], ["--practice-deployment", str(uuid4())]]:
        rejected = CliRunner().invoke(
            app,
            [
                "orchestration",
                "hosted",
                "launch",
                deployment,
                "--output",
                str(path),
                *bad,
            ],
        )
        assert rejected.exit_code == 5
        assert "different practice" in rejected.output
    assert len(calls) == 2
    assert path.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize(
    "change", [None, "missing", "wrong_id", "count", "boolean", "limit"]
)
def test_practice_preflight_verifies_report_and_preserves_read_only_cli(
    tmp_path, monkeypatch, change
):
    from edsl.workflows.templates import load_template

    source = tmp_path / "experiment.json"
    experiment = load_template("battle-of-sexes").expand({"rounds": 1})
    experiment.save(source)
    practice = str(uuid4())
    report = {
        "type": "hosted_experiment_validation",
        "version": 1,
        "valid": True,
        "counts": {"participants": 2, "steps": 2, "work_items_upper_bound": 4},
        "limits": {"participants": 32, "steps": 200, "work_items_upper_bound": 2000},
        "errors": [],
        "admission": {
            "policy": "all_humans_complete_practice",
            "practice_deployment_id": practice,
            "practice_runs": 2,
            "participants_per_practice": 4,
            "steps_per_practice": 13,
            "items_per_practice": 13,
            "total_practice_items": 26,
            "practice_item_limit": 2000,
        },
    }
    if change == "missing":
        del report["admission"]
    elif change == "wrong_id":
        report["admission"]["practice_deployment_id"] = str(uuid4())
    elif change == "count":
        report["admission"]["total_practice_items"] = 25
    elif change == "boolean":
        report["admission"]["practice_runs"] = True
    elif change == "limit":
        report["admission"]["practice_item_limit"] = 20
    client = HostedClient.__new__(HostedClient)

    def request(method, path, payload):
        assert (method, path) == ("POST", "experiments/validate")
        assert payload["practice_deployment_id"] == practice
        assert payload["definition"] == experiment.to_dict()
        return report

    monkeypatch.setattr(client, "request", request)
    monkeypatch.setattr(cli, "HostedClient", lambda url: client)
    response = CliRunner().invoke(
        app,
        [
            "orchestration",
            "hosted",
            "validate",
            "--file",
            str(source),
            "--practice-deployment",
            practice,
        ],
    )
    assert response.exit_code == (6 if change else 0), response.output
    envelope = json.loads(response.output)
    if change:
        assert "invalid practice admission report" in envelope["error"]["message"]
    else:
        assert envelope["data"]["admission"] == report["admission"]
    assert list(tmp_path.iterdir()) == [source]
